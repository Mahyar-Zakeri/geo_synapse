"""Validation on identical images; citizens and experts remain separate."""
import math
from collections import Counter, defaultdict
from statistics import median
from scipy.stats import spearmanr, wilcoxon
from app.models.evaluation import LEGACY_PROMPT_LEVELS, MODEL_EVALUATOR_TYPES, PROMPT_LEVELS
from app.prompts.rubrics import INDICES_METADATA


def calculate_prediction_metrics(y_true, y_pred):
    pairs = [(a, b) for a, b in zip(y_true, y_pred) if a is not None and b is not None]
    if not pairs:
        return dict(mae=None, rmse=None, sample_count=0)
    return dict(mae=sum(abs(a-b) for a, b in pairs)/len(pairs),
        rmse=math.sqrt(sum((a-b)**2 for a, b in pairs)/len(pairs)), sample_count=len(pairs))


def calculate_quadratic_weighted_kappa(y_true, y_pred):
    pairs = [(a, b) for a, b in zip(y_true, y_pred) if a is not None and b is not None]
    if len(pairs) < 2:
        return None
    observed = sum((a-b)**2 for a, b in pairs) / len(pairs)
    expected = sum((a-b)**2 for a, _ in pairs for _, b in pairs) / len(pairs)**2
    return 1 - observed / expected if expected else None


def run_wilcoxon_paired_test(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 5:
        return dict(statistic=None, p_value=None, significant=None, sample_size=len(pairs), message='داده زوجی کافی نیست؛ حداقل پنج تصویر لازم است.')
    if all(x == y for x, y in pairs):
        return dict(statistic=0, p_value=1, significant=False, sample_size=len(pairs))
    result = wilcoxon([x for x, _ in pairs], [y for _, y in pairs], method='auto')
    return dict(statistic=float(result.statistic), p_value=float(result.pvalue), significant=bool(result.pvalue < .05), sample_size=len(pairs))


def calculate_ordinal_krippendorff_alpha(ratings_matrix):
    """Coincidence-weighted ordinal alpha; rows=raters, columns=images.

    Ordinal distances use cumulative marginal counts, not squared raw scores.
    Singleton items are excluded from both observed and expected coincidences.
    """
    if not ratings_matrix:
        return None
    units = []
    for column in zip(*ratings_matrix):
        values = [v for v in column if v is not None and math.isfinite(v)]
        if len(values) > 1:
            units.append(values)
    counts = Counter(v for unit in units for v in unit)
    n = sum(counts.values())
    if n < 2 or len(counts) < 2:
        return None
    categories = sorted(counts)
    def distance(a, b):
        if a == b:
            return 0
        lo, hi = sorted((a, b))
        return (sum(counts[k] for k in categories if lo <= k <= hi) - (counts[lo] + counts[hi])/2)**2
    observed = sum(sum(distance(a,b) for i,a in enumerate(unit) for j,b in enumerate(unit) if i != j)/(len(unit)-1) for unit in units)/n
    expected = sum(counts[a]*counts[b]*distance(a,b) for a in categories for b in categories)/(n*(n-1))
    return 1-observed/expected if expected else None


def validation_report(images, evaluations, experiment_id=None):
    accepted = {image['image_id']: image for image in images if image['review_status'] == 'ACCEPTED'}
    valid_images = {image_id for image_id, image in accepted.items() if image['dataset_split'] == 'validation'}
    experiment_models, level_sets = {}, defaultdict(set)
    by_image = defaultdict(list)
    for entry in evaluations:
        image_id = entry['image_id']
        experiment = entry.get('experiment_id')
        evaluator = entry['evaluator_type']
        if image_id in valid_images:
            by_image[image_id].append(entry)
        if image_id in accepted and experiment and evaluator in MODEL_EVALUATOR_TYPES:
            config = entry.get('run_config', {})
            experiment_models[experiment] = config.get('model')
            level_sets[experiment].update(config.get('prompt_hashes', ()))
            level_sets[experiment].add(evaluator.removeprefix('MLLM_'))
    experiments = sorted(experiment_models)
    if experiment_id is None and len(experiments) == 1:
        experiment_id = experiments[0]
    levels = PROMPT_LEVELS if experiment_id not in level_sets or 'GUIDED' in level_sets[experiment_id] else LEGACY_PROMPT_LEVELS
    required = tuple('MLLM_' + level for level in levels)
    latest_runs = {}
    for image_id, rows in by_image.items():
        runs = defaultdict(dict)
        for row in rows:
            if row.get('experiment_id') == experiment_id and row.get('run_id'):
                runs[row['run_id']][row['evaluator_type']] = row
        latest_runs[image_id] = next((run for run in reversed(runs.values()) if all(key in run for key in required)), None)
    report = dict(experiments=experiments, experiment_models=experiment_models, experiment_id=experiment_id, reference_raters_per_group=3,
        prompt_levels=levels, validation_images=len(valid_images), groups={},
        message='مقایسهٔ هر شاخص روی عکس‌های مشترک با سه ارزیابی مستقل در هر گروه و خروجی کامل پرامپت‌های همان آزمایش انجام می‌شود.')
    keys = [*INDICES_METADATA, 'overall_quality']
    def score(record, key):
        if key == 'overall_quality':
            return record.get(key)
        value = record.get(key, {})
        return value.get('score') if value.get('is_judgeable') else None
    report['human_overall_spearman'] = {}
    for group in ('URBAN_EXPERT', 'CITIZEN'):
        humans_by_image = {
            iid: {r['evaluator_id']: r for r in rows if r['evaluator_type'] == group}
            for iid, rows in by_image.items()
        }
        metrics = {}
        associations = {}
        for key in keys:
            reference, image_ids = [], []
            predictions = {level: [] for level in PROMPT_LEVELS}
            judgeable = {level: 0 for level in levels}
            complete_run_images = 0
            matrices, indicator_medians, overall_medians = [], [], []
            for iid, humans in humans_by_image.items():
                human_scores = [score(r, key) for r in humans.values()]
                if len(humans) != 3:
                    continue
                matrices.append(human_scores)
                if any(v is None for v in human_scores):
                    continue
                overall_scores = [score(r, 'overall_quality') for r in humans.values()]
                if key != 'overall_quality' and all(v is not None for v in overall_scores):
                    indicator_medians.append(median(human_scores))
                    overall_medians.append(median(overall_scores))
                run = latest_runs[iid]
                if not run:
                    continue
                complete_run_images += 1
                scores = {level: score(run['MLLM_' + level], key) for level in levels}
                for level, value in scores.items():
                    judgeable[level] += value is not None
                if any(value is None for value in scores.values()):
                    continue
                reference.append(median(human_scores))
                image_ids.append(iid)
                for level, value in scores.items():
                    predictions[level].append(value)
            statistics = {
                level.lower(): dict(calculate_prediction_metrics(reference, scores),
                    qwk=calculate_quadratic_weighted_kappa(reference, scores))
                for level, scores in predictions.items()
            }
            metrics[key] = dict(image_ids=image_ids, **statistics, model_judgeable_counts=judgeable,
                complete_run_images=complete_run_images,
                absolute_error_wilcoxon=run_wilcoxon_paired_test(
                    [abs(a-b) for a,b in zip(reference,predictions['BASE'])],
                    [abs(a-e) for a,e in zip(reference,predictions['EXPERT'])]),
                ordinal_alpha=calculate_ordinal_krippendorff_alpha(list(zip(*matrices))) if matrices else None)
            if key != 'overall_quality':
                rho = None
                if len(indicator_medians) >= 5 and min(len(set(indicator_medians)), len(set(overall_medians))) > 1:
                    rho = float(spearmanr(indicator_medians, overall_medians).statistic)
                associations[key] = {'rho': rho, 'sample_count': len(indicator_medians)}
        report['groups'][group] = metrics
        report['human_overall_spearman'][group] = associations
    comparisons = {}
    for key in keys:
        citizens, experts = [], []
        for rows in by_image.values():
            groups = [{r['evaluator_id']: score(r, key) for r in rows if r['evaluator_type'] == g} for g in ('CITIZEN','URBAN_EXPERT')]
            if all(len(g) == 3 and all(v is not None for v in g.values()) for g in groups):
                citizens.append(median(groups[0].values())); experts.append(median(groups[1].values()))
        comparisons[key] = run_wilcoxon_paired_test(citizens, experts)
    report['citizen_vs_expert'] = comparisons
    return report

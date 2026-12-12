"""Length-weighted summaries and seeded permutation inference in metre distances."""
import numpy as np
from app.services.sampling_service import haversine_distance
from app.prompts.rubrics import INDICES_METADATA


def aggregate_segment_scores(evaluations_by_segment, segments_metadata):
    result = []
    for segment in segments_metadata:
        records = evaluations_by_segment.get(segment['segment_id'], [])
        scores = [r['overall_quality'] for r in records if r.get('overall_quality') is not None]
        mean = sum(scores)/len(scores) if scores else None
        indices, counts = {}, {}
        for key in INDICES_METADATA:
            values = [r[key]['score'] for r in records if r.get(key, {}).get('is_judgeable') and r[key]['score'] is not None]
            indices[key] = sum(values)/len(values) if values else None
            counts[key] = len(values)
        result.append(dict(segment_id=segment['segment_id'], street_name=segment['street_name'],
            length_meters=segment['length_meters'], valid_images_count=len(scores),
            mean_overall_quality=mean, indices_means=indices, indices_counts=counts,
            quality_class='INSUFFICIENT_DATA' if mean is None else 'LOW_QUALITY' if mean < 3 else 'MODERATE_QUALITY' if mean < 4 else 'HIGH_QUALITY',
            geometry=dict(start=segment['start'], end=segment['end'],
                vertices=segment.get('vertices', [segment['start'], segment['end']]))))
    return result


def calculate_station_weighted_score(segments):
    valid = [s for s in segments if s['mean_overall_quality'] is not None]
    length = sum(s['length_meters'] for s in valid)
    total = sum(s['length_meters'] for s in segments)
    return dict(station_score=sum(s['mean_overall_quality']*s['length_meters'] for s in valid)/length if length else None,
        evaluated_corridors_length_meters=length, total_corridors_length_meters=total,
        length_coverage_fraction=length/total if total else 0, total_segments_evaluated=len(valid))


def _weights(coordinates, radius):
    n = len(coordinates)
    return np.array([[float(haversine_distance(*a, *b) <= radius) for b in coordinates] for a in coordinates]).reshape(n, n)


def calculate_global_morans_i(values, coordinates, permutations=999, seed=42, radius_meters=150):
    n = len(values)
    if n < 20 or len(coordinates) != n or len(set(values)) < 2:
        return dict(morans_i=None, p_value=None, status='INSUFFICIENT_DATA', sample_count=n)
    weights = _weights(coordinates, radius_meters)
    np.fill_diagonal(weights, 0)
    sums = weights.sum(axis=1)
    weights = np.divide(weights, sums[:, None], out=np.zeros_like(weights), where=sums[:, None] != 0)
    if not weights.sum():
        return dict(morans_i=None, p_value=None, status='NO_NEIGHBORS', sample_count=n)
    centered = np.array(values)-np.mean(values)
    def statistic(v):
        return n/weights.sum() * (v @ weights @ v) / (v @ v)
    observed = statistic(centered)
    rng = np.random.default_rng(seed)
    expected = -1/(n-1)
    simulated = [statistic(rng.permutation(centered)) for _ in range(permutations)]
    p = (1+sum(abs(v-expected) >= abs(observed-expected) for v in simulated))/(permutations+1)
    return dict(morans_i=float(observed), p_value=p, expected_i=expected, sample_count=n,
        permutations=permutations, seed=seed, radius_meters=radius_meters, isolated_points=int(sum(sums == 0)), status='OK')


def calculate_getis_ord_gi(values, coordinates, permutations=999, seed=42, radius_meters=150):
    n = len(values)
    if n < 20 or len(coordinates) != n or len(set(values)) < 2:
        return []
    x = np.asarray(values, dtype=float)
    weights = _weights(coordinates, radius_meters)  # Gi* includes self.
    sums = weights.sum(axis=1)
    denom = x.std() * np.sqrt(np.maximum(0, (n*(weights**2).sum(axis=1)-sums**2)/(n-1)))
    observed = np.divide(weights@x-x.mean()*sums, denom, out=np.zeros(n), where=denom > 0)
    rng, extreme = np.random.default_rng(seed), np.zeros(n)
    for _ in range(permutations):
        shuffled = rng.permutation(x)
        z = np.divide(weights@shuffled-x.mean()*sums, denom, out=np.zeros(n), where=denom > 0)
        extreme += abs(z) >= abs(observed)
    p = (extreme+1)/(permutations+1)
    # Holm family-wise correction for simultaneous local tests.
    order = np.argsort(p)
    adjusted = np.empty(n)
    running = 0
    for rank, idx in enumerate(order):
        running = max(running, min(1, p[idx]*(n-rank)))
        adjusted[idx] = running
    return [dict(point_index=i, gi_z_score=float(observed[i]), p_value=float(p[i]),
        adjusted_p_value=float(adjusted[i]), correction='Holm',
        cluster_type=('HOTSPOT_HIGH_QUALITY' if observed[i] > 0 else 'COLDSPOT_LOW_QUALITY') if denom[i] > 0 and adjusted[i] < .05 else 'NOT_SIGNIFICANT') for i in range(n)]

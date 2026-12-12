"""Launch this checkout on its own port, regardless of the caller's directory."""
import argparse
import os
from pathlib import Path
import socket

from dotenv import load_dotenv
import uvicorn

ROOT = Path(__file__).resolve().parent


def main():
    load_dotenv(ROOT / '.env', override=False)
    parser = argparse.ArgumentParser(description='Run the Didehrah GeoAI dashboard.')
    parser.add_argument('--host', default=os.getenv('GEOAI_HOST', '127.0.0.1'))
    parser.add_argument('--port', type=int, default=int(os.getenv('GEOAI_PORT', '8010')))
    parser.add_argument('--reload', action='store_true', help='Reload after local code changes.')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535.')
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((args.host, args.port))
    except OSError:
        parser.exit(1, f'Cannot bind {args.host}:{args.port}. Another application may be using it. '
                       'Choose a free port with --port; keep other applications running.\n')
    os.chdir(ROOT)
    print(f'Didehrah dashboard: http://{args.host}:{args.port}/', flush=True)
    uvicorn.run('app.main:app', host=args.host, port=args.port, reload=args.reload,
                reload_dirs=[str(ROOT / 'app'), str(ROOT / 'config')] if args.reload else None)


if __name__ == '__main__':
    main()

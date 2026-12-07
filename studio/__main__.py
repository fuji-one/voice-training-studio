"""Portable localhost launcher. Runtime data and port are explicitly configurable."""
import argparse
import os
from pathlib import Path


def port_number(value):
    try:port=int(value)
    except (ValueError,TypeError):raise argparse.ArgumentTypeError('port must be an integer between 1 and 65535')
    if not 1<=port<=65535:raise argparse.ArgumentTypeError('port must be between 1 and 65535')
    return port


def main(argv=None):
    parser=argparse.ArgumentParser(description='Run Voice Training Studio on this computer.')
    parser.add_argument('--port',type=port_number,default=os.environ.get('VOICE_STUDIO_PORT','8765'))
    parser.add_argument('--data-dir',type=Path,help='Data directory; defaults to VOICE_STUDIO_HOME or .studio in the working directory.')
    args=parser.parse_args(argv)
    if args.data_dir is not None:os.environ['VOICE_STUDIO_HOME']=str(args.data_dir.expanduser().resolve())
    import uvicorn
    uvicorn.run('studio.app:app',host='127.0.0.1',port=args.port)


if __name__=='__main__':main()

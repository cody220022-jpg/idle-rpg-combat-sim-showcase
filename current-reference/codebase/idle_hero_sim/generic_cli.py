"""Choose a public generic engine path; real-content rosters are unavailable."""
import argparse
import importlib
import sys

ENGINE_MODULES={"object":"packet_runner","indexed":"fast_packet_runner","opcode":"fast_opcode_runner","numba":"fast_numba_runner","screening":"fast_screening_runner"}

def main():
    parser=argparse.ArgumentParser(description=__doc__,add_help=False)
    parser.add_argument("--roster",choices=("generic",),default="generic")
    parser.add_argument("--engine",choices=tuple(ENGINE_MODULES),default="object")
    args,remaining=parser.parse_known_args()
    sys.argv=[sys.argv[0],*remaining]
    return importlib.import_module("."+ENGINE_MODULES[args.engine],__package__).main()

if __name__=="__main__":
    main()

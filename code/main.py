"""Run in offline mode. No external credentials required or read."""

import argparse
import signal
from batch import run

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--pilot", type=int, default=0)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    run(args.sample, args.pilot)

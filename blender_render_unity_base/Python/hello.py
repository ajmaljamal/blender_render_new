# hello.py
import argparse, time

parser = argparse.ArgumentParser()
parser.add_argument("--who", default="World")
parser.add_argument("--count", type=int, default=1)
args = parser.parse_args()

for i in range(args.count):
    print(f"Hello, {args.who}! {i+1}/{args.count}")
    time.sleep(0.2)

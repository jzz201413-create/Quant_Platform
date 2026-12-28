"""Executed only with Quant_Data's Python; reuse the actual converter."""
import argparse
from pathlib import Path
from output_management.adapters import QlibTargetAdapter
from dataclasses import asdict
import json

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--qfq",type=Path,required=True);p.add_argument("--provider",type=Path,required=True)
    a=p.parse_args()
    result=QlibTargetAdapter().convert(a.qfq,a.provider,adjustment="qfq",options={})
    print(json.dumps(asdict(result),ensure_ascii=False))
if __name__=="__main__":main()

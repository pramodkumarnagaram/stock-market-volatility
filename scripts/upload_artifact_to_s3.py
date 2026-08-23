from __future__ import annotations

import argparse
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload a model/data artifact to S3.")
    parser.add_argument("--bucket", default=os.environ.get("STATE_BUCKET"))
    parser.add_argument("--file", default="data/model_artifacts/historical_confidence.json")
    parser.add_argument("--key", default="model_artifacts/historical_confidence.json")
    args = parser.parse_args()

    if not args.bucket:
        raise SystemExit("STATE_BUCKET is required, or pass --bucket.")

    path = Path(args.file)
    if not path.exists():
        raise SystemExit(f"File does not exist: {path}")

    import boto3

    boto3.client("s3").upload_file(str(path), args.bucket, args.key)
    print(f"Uploaded {path} to s3://{args.bucket}/{args.key}")


if __name__ == "__main__":
    main()

"""Only the AWS services the app calls. The stock hook packs all of them, which makes the program large and slow to open."""
from PyInstaller.utils.hooks import collect_data_files

SERVICES = ("s3", "sts", "bedrock", "bedrock-runtime", "sso", "sso-oidc")
datas = collect_data_files("botocore", includes=["cacert.pem", "data/*.json", *(f"data/{s}/**/*" for s in SERVICES)])

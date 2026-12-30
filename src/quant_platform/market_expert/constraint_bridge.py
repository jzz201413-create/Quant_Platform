"""Flag-gated E21 synthetic teaching adapter. No data or order side effects."""
import hashlib,json
from pathlib import Path
from .constraint_sandbox import ExpertConstraintSandbox, SandboxError, MAX_BODY

VERSION="E21-sandbox-v1"
CORE_SHA256="6cb3fe047873ead6486eca03582238ecaa1435fb789c2678e40fe3b6cb538d1c"
FIXTURE_SHA256="f8a364dedaa268ec0ed63eb743a8f2e35cc0da3b70455e86ee93e7698300ef35"
ROOT=Path(__file__).resolve().parent

def core_integrity():
    if hashlib.sha256((ROOT/"constraint_sandbox.py").read_bytes()).hexdigest()!=CORE_SHA256:
        raise SandboxError("CORE_HASH_MISMATCH","module")

def constraint_examples():
    core_integrity()
    raw=(ROOT/"constraint_fixture.json").read_bytes()
    if hashlib.sha256(raw).hexdigest()!=FIXTURE_SHA256:
        raise SandboxError("FIXTURE_HASH_MISMATCH","fixture")
    return dict(ExpertConstraintSandbox().examples(),fixture=json.loads(raw),version=VERSION,
                core_sha256=CORE_SHA256,fixture_sha256=FIXTURE_SHA256,feature_enabled=True)

def evaluate_intent(body):
    core_integrity()
    r=ExpertConstraintSandbox().run("evaluate_intent",body)
    canonical=json.dumps(r,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    return dict(r,audit=dict(version=VERSION,core_sha256=CORE_SHA256,
                             input_sha256=hashlib.sha256(body).hexdigest(),
                             response_sha256=hashlib.sha256(canonical).hexdigest(),
                             response_hash_scope="canonical-json-without-audit",
                             execution_allowed=False))

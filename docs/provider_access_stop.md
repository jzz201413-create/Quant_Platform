# Provider access-denial guard

The vendored Quant_Data collector stops the current collection on structured HTTP
401 (unauthorized), 403 (forbidden), or 429 (rate limit) responses. Managed
provider retries, legacy collector retries, batch/CLI collection and pipeline
stage retry all respect this refusal. Ordinary transient errors retain the
existing bounded retry policy. Resolve access or rate-limit conditions before
manually resuming a collection.

This is a **Quant_Platform vendored patch** on top of the Quant_Data upstream
revision recorded in `modules.lock.json`; the upstream repository itself has
not been changed here. Preserve this patch or verify equivalent behavior when
updating the vendored module. Already committed files are not removed by the
guard; a stopped pipeline may require normal recovery/registration after
access is restored.

The regression tests use synthetic HTTP errors with no live vendor requests.
This is not a BaoStock integration or socket/pagination fix. A synchronous
provider without a supported timeout still cannot be forcibly cancelled by
this guard.

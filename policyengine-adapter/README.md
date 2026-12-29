# Jalada PolicyEngine Adapter

This service maps bounded financial households to PolicyEngine and returns
normalized calculation facts and parameters over authenticated private HTTP.
It contains no Jalada planning, Roth orchestration, Form 8801 carryforward logic,
1120-PC workpapers, customer records, or database credentials.

## License and source status

Copyright (c) 2026 Jalada LLC. The adapter is licensed under the GNU Affero
General Public License, version 3 only (`AGPL-3.0-only`). See [LICENSE](LICENSE).
It comes without warranty, as described in the license. You may redistribute
and modify it under those terms. Dependency licenses and notices retain their
own terms; exact-version upstream supplements and their immutable source
provenance are recorded in `license-supplements.json` and `third-party-licenses/`.
See [NOTICE.md](NOTICE.md) and [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).
The exported `python-service-runtime/service_security.py` and its tests are
included under the adapter license; see the scoped runtime license notice.
This grant does not cover other Jalada Portal code.

The public source is at https://github.com/Jalada-LLC/policyengine-adapter.
Each release tag is `source-` and the adapter source identity, so a running
build can be matched to its exact source. No upstream issue or pull request has
been submitted for these changes.

## Dependencies and local modifications

The direct reviewed pins are PolicyEngine US **2.137.9**, PolicyEngine Core
**3.36.1**, and SPM Calculator **1.1.0**. `requirements.txt` is the direct
inventory; `requirements.lock.txt` constrains the resolved runtime dependency
closure. `dependency-licenses.json` records actual distribution versions and
license metadata from the pinned Linux x86_64 wheels used for the container
target. The wheels were inspected as package data, not executed on the Mac. Rebuild notices and review calculations when dependencies
change. Do not substitute a newer PolicyEngine release without regression tests.

The following compatibility behavior remains in `app/calculation.py`:

- `_patch_policyengine_amt_non_agi_income` adds `amt_non_agi_income` to both
  `amt_income` and `ca_pre_exemption_amti`, through their `.adds` lists or by
  wrapping their formulas. This changes upstream runtime behavior, including
  federal and California AMTI. It is not an unmodified upstream installation in
  operation.
- `_register_charitable_cash_carryover` adds a carryover input and wraps
  `charitable_deduction_for_non_itemizers`, so cash gifts carried in from
  earlier years do not count toward the non-itemizer deduction.
- `_register_qbi_by_business` adds per-business inputs and wraps
  `qualified_business_income`, `sstb_qualified_business_income` and
  `qbid_amount`, so each listed business gets its own section 199A W-2 wage and
  UBIA limit. Tax units that list no business keep the upstream formulas.
- Explicit Medicare wages use a separate PolicyEngine simulation for additional
  Medicare tax. This avoids changing Social Security, self-employment deductions,
  or income-tax AGI in the primary simulation.
- Colorado uses `co_income_tax` instead of the generic state aggregate so its
  AMT is included through the upstream Colorado formula.

Reviewers should inspect the complete mapping and normalization code, not only
these notes.

## Build and run

The source archive preserves two top-level directories: `policyengine-adapter/`
and `python-service-runtime/`. Run these commands from the archive root.
Python 3.13 and an internet connection to the Python package index are required.
The base Python image and operating-system packages are external build inputs.

```sh
python3.13 -m venv .venv
.venv/bin/pip install -r policyengine-adapter/requirements.txt -c policyengine-adapter/requirements.lock.txt
# Supply a fresh local key through the environment; do not put it in source.
export POLICYENGINE_ADAPTER_API_KEY="$(python3.13 -c 'import secrets; print(secrets.token_urlsafe(32))')"
cd policyengine-adapter
PYTHONPATH=../python-service-runtime ../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001 --no-access-log --no-proxy-headers
```

Build the same isolated container from the archive root:

```sh
docker build -f policyengine-adapter/Dockerfile.service -t jalada-policyengine-adapter .
```

The Dockerfile uses an explicit build-context allowlist and a non-root user.
No private service source is required. The adapter requires its own key and
rejects database/customer-auth credentials. Keep deployment private; the
`railway.toml` file is a settings reference. Source publication does not require
making the calculation endpoint public.

## Verify

From the archive root:

```sh
.venv/bin/pip install -r policyengine-adapter/requirements-test.txt -c policyengine-adapter/requirements.lock.txt httpx==0.28.1
PYTHONPATH=python-service-runtime:policyengine-adapter .venv/bin/python -m pytest policyengine-adapter/tests python-service-runtime/tests
```

`/health` reports `engine_code_version`; authenticated `/metadata` reports the
same identity. The hash includes all adapter Python source, direct requirements,
resolved constraints, and shared security-module bytes. `SOURCE_MANIFEST.json`
in the export records this identity and SHA-256 values for every exported file.
A build must use the matching source and constraints for the portal source link.
The archive is source and build input, not a prebuilt image or a claim that a
production deployment has been verified.

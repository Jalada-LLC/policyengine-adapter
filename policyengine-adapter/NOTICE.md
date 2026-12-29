# Upstream and modification notices

Jalada PolicyEngine Adapter — Copyright (c) 2026 Jalada LLC.
Licensed under AGPL-3.0-only; see LICENSE. No warranty is provided under that license.

This adapter uses, and is not endorsed by:

| Distribution | Reviewed version | Upstream | License evidence |
| --- | --- | --- | --- |
| policyengine-us | 2.137.9 | https://github.com/PolicyEngine/policyengine-us | Installed wheel's AGPL v3 classifier and `dist-info/licenses/LICENSE` |
| policyengine-core | 3.36.1 | https://github.com/PolicyEngine/policyengine-core | Installed wheel's AGPL v3 classifier and `dist-info/licenses/LICENSE` |
| spm-calculator | 1.1.0 | https://github.com/PolicyEngine/spm-calculator | Installed wheel's `License-Expression: MIT` and `dist-info/licenses/LICENSE` |

The exact upstream license texts and available copyright notices are preserved
in THIRD_PARTY_NOTICES.txt. Distribution metadata and transitive dependencies
are recorded in dependency-licenses.json. Pyvis 0.3.2 does not ship a license
file in its inspected wheel; its BSD 3-Clause text is included as a separate
upstream supplement verified against the official v0.3.2 tag and recorded
immutable commit. See license-supplements.json and third-party-licenses/.
Supplements do not imply that a file was present in the installed wheel.
A missing metadata field is not an
assertion that no license or copyright applies. Do not replace upstream names
with Jalada's copyright notice.

Jalada's runtime modifications were retained in the adapter on 2026-09-24:
AMTI `.adds` wiring, isolated Medicare-wage simulation, and Colorado variable
selection. README.md describes their behavior and locations. On 2026-10-01,
Jalada added licensing, dependency constraints, source export and transparency
metadata, and boundary checks; the adapter calculation code was preserved.
Later changes, present in the first public release on 2026-12-29, added the
charitable cash carryover input and the per-business section 199A deduction, and
wrap the AMTI formulas where upstream no longer uses `.adds` lists. Dependency
upgrades can affect upstream calculations and these runtime patches, so each
upgrade needs regression verification.

The public source is at https://github.com/Jalada-LLC/policyengine-adapter. No
issue or pull request has been submitted to PolicyEngine upstream.

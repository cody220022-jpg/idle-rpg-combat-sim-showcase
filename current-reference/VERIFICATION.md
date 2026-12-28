# Verification of current generic reference export

Checked December 28, 2026. Source: accepted December 18 neutral-fixture reference implementation. Private roster-specific branches, data and game rules were omitted. The private production checkout was not modified.

| Packet | Battle rows | Unit rows | Result |
| --- | ---: | ---: | --- |
| 1v1 | 121 | 242 | exact emitted CSV bytes match |
| 2v2 | 3025 | 12100 | exact emitted CSV bytes match |
| 3v3 | 200 | 1200 | exact emitted CSV bytes match |
| 4v4 | 200 | 1600 | exact emitted CSV bytes match |
| 5v5 | 200 | 2000 | exact emitted CSV bytes match |

The three larger packets were bounded to 200 rows; 1v1 and 2v2 were complete. All tests used 500 ticks and the same 11-module neutral registry. A fresh wheel was built and installed locally using the pinned dependencies. The tested installed package ran 22 tests, then emitted the rows above. The retained 1v1 fixture is directly reproducible through the public test. The larger comparison is summarized from the separate accepted private reference and is not claimed to be independently reproducible against that private source.

The reference export does not include the current fast indexed, opcode or native production kernels. The original public snapshot remains separately labeled as historical.

Fixture SHA-256: Git-stored LF blob `8b6ae8c094ee9260662d8bf68a6f110eacd59182c1b0aa36459a1105c6d81e8e`; Windows CRLF generation `2bcbc713164b6a996192e58408a693e4a1fd5fc74d7d5ab27552fa99f7e51e49`. The public receipt test compares CSV line contents to tolerate platform line endings.

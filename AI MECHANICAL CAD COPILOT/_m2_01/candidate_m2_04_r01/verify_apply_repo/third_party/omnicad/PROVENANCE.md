# CAD-RES-OMNICAD-01 — Offline intake / dimension pilot

Source: https://github.com/Haruhi764/OmniCAD-Skill (ZIP supplied by Owner, v1.3.0).
Source ZIP SHA-256: 71057627d28f385b4ccfd0b96665b6bd39036631636b6e662b1a5aa69b74c06b.
Upstream HEAD previously read: f717b5b64c79ae8d09d4aa793aac70e9698e6696. Full ZIP-to-HEAD equivalence is not claimed. SOURCE_INDEX.json contains hashes of exact selected ZIP bytes. Original copyright and MIT notice preserved in reference/omnicad/LICENSE. Reference modules retain their original content; not installed, not imported by the pilot, not a complete runnable upstream package. OmniGB data/license and Windows executable entrypoints were not imported into product.

Adaptation: independently implemented `mechcad/dimension_consistency.py` using the architecture of OmniCAD `dimensions.py:geometry_errors` (witness verification, get_measurement, text override), `units.py` (explicit model units), `tests/test_v1.py:test_tampered_dimension` (tampering regression), and `acceptance.py` (separation of scoped check from acceptance). The pilot additionally measures an explicitly mapped native LINE/CIRCLE independently of the dimension. No upstream standard claims are validated or imported into the Verified Knowledge Registry.

Target baseline read-only inspection: CAD Copilot commit 2387e8c00a8ece71ca75c0b27c796ab30b7d82ef. `mechcad/cad_parser.py` blob 2c24deb19e5a428b1164a5d85dd8bae4b0eea641; `geometry_analyzer.py` blob 0ac0704bc721a75a6f6fcf0519238123b55363ef; requirements.txt blob 51591d0744902e23b3ba853a73c7a3be339168ed. Existing modules were not changed. The new module is standalone and was tested in Linux Python 3.13, ezdxf 1.4.4, not Windows Python 3.15.2. Full project regression not rerun. No remote write.

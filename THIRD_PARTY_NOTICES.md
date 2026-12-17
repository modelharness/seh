# Third-Party Notices

This project interacts with or depends on the following open-source projects:

- **Eclipse Capella / Sirius / Eclipse Platform** — Licensed under the Eclipse Public License 2.0 (`EPL-2.0`). SEH does not redistribute Eclipse Capella binaries or the Eclipse IFE sample archive on its main branch; users supply their own Capella 7.1.0 installation (and may optionally extract the IFE sample locally using `scripts/fetch_ife_example.py`).
- **py-capellambse** (`capellambse`) — The installed package declares `Apache-2.0 AND OFL-1.1`. Used as the Python metamodel reader/writer API.
- **jsonschema** — Licensed under the MIT License. Used for Draft 2020-12 schema validation of evidence, proposals, and parametric budget/trade studies.
- **OMG ReqIF 1.2** — Object Management Group Requirements Interchange Format (`http://www.omg.org/spec/ReqIF/20110401/reqif.xsd`). Implemented via Python's standard library XML support.
- **OMG SysML v2 / KerML & Eclipse SysON** — SEH implements a clean-room Apache-2.0 textual parser, SI/ISQ dimensional evaluator, LSP 3.17 server, and OMG Systems Modeling API v2 HTTP client in `src/seh/backends/sysmlv2/`; no EPL-2.0 SysML v2 Pilot or SysON source code is copied or redistributed.
- **Optional Report Toolchain (`[reports]` extra & `.tools/`)** — `python-docx` (MIT), `Jinja2` (BSD-3-Clause), `pypdf` (BSD-3-Clause), `pdf2image` (MIT), plus user-fetched external Graphviz, LibreOffice, and Poppler binaries when rendering DOCX/PDF bundles.
- **OpenSSH (`ssh-keygen -Y`)** — External system binary optionally invoked for detached `SSHSIG` cryptographic signing and verification.

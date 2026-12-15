# Third-Party Notices

This project interacts with or depends on the following open-source projects:

- **Eclipse Capella / Sirius / Eclipse Platform** — Licensed under the Eclipse Public License 2.0 (`EPL-2.0`). SEH does not redistribute Eclipse Capella binaries or the Eclipse IFE sample archive on its main branch; users supply their own Capella 7.1.0 installation (and may optionally extract the IFE sample locally using `scripts/fetch_ife_example.py`).
- **py-capellambse** (`capellambse`) — The installed package declares `Apache-2.0 AND OFL-1.1`. Used as the Python metamodel reader/writer API.
- **jsonschema** — Licensed under the MIT License. Used for Draft 2020-12 schema validation of evidence, proposals, and parametric budget/trade studies.
- **OMG ReqIF 1.2** — Object Management Group Requirements Interchange Format (`http://www.omg.org/spec/ReqIF/20110401/reqif.xsd`). Implemented via Python's standard library XML support.
- **OpenSSH (`ssh-keygen -Y`)** — External system binary optionally invoked for detached `SSHSIG` cryptographic signing and verification.

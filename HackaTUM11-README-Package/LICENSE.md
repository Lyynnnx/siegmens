# License

## 1. General
This repository was created for and is provided solely for use during the hackathon HACK@TUM 2026 at TU München.
Every part of this work (code, simulation, software artifacts, and any other documents and information), hereinafter the `Challenge Material`, was created to support the hackathon. It is neither production grade nor included in any product of Siemens.

## 2. Terminology
The key words _MUST_, _MUST NOT_, _SHALL_, _SHALL NOT_, _SHOULD_, _SHOULD NOT_ and _MAY_ in this document are to be interpreted as described in BCP 14 ([RFC 2119](https://www.rfc-editor.org/rfc/rfc2119), [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174)) when, and only when, they appear in all capitals, as shown here.

## 3. Participants
Use of this repository is restricted to individuals and teams who actively participate in the hackathon HACK@TUM 2026, held 27–29 November 2026 at TU München, and who have registered for the Siemens challenge. They are hereinafter called `Participants`.

Any other party _SHALL NOT_ use any of the Challenge Material.

## 4. Permitted use
During HACK@TUM 2026, `Participants` _MAY_ use, run, copy and modify the Challenge Material and create derivative works based on it, solely for working on the Siemens challenge. `Participants` _MAY_ display and present their work, including the parts based on the Challenge Material, during HACK@TUM 2026.

After 29 November 2026, `Participants` _MAY_ keep a copy of the Challenge Material and of their work to illustrate the ideas and work they presented during HACK@TUM 2026, and _MAY_ display that work for this purpose. `Participants` _SHALL NOT_ make the Challenge Material, or any work containing or derived from it, available to any other party without prior alignment with Siemens AG.

## 5. Restrictions
Except as permitted in section 4, `Participants` _SHALL NOT_ reproduce, re-publish, distribute, display, modify or create derivative works based on all or any portion of the Challenge Material, in any medium, whether printed, electronic or otherwise, for any purpose, without the express prior written consent of Siemens AG.

Additionally, `Participants` _SHALL NOT_ sell, rent, lease, trade or otherwise transfer the Challenge Material in any way, shape or form to any person or entity without the express prior written consent of Siemens AG.

## 6. Participants' solutions and ideas
Solutions and ideas developed by `Participants` remain their own.

Where a solution builds on, contains or is derived from the Challenge Material, `Participants` and Siemens AG _SHALL_ align on its use before it is used beyond the scope permitted in section 4.

## 7. Third-party components
The Challenge Material uses the third-party components listed below. Each is licensed under its own license, which applies without any change. Nothing in this document restricts, modifies or replaces the rights granted by those licenses. The same applies to the transitive dependencies of these components.

| Component | Used in | License |
|---|---|---|
| [Flask](https://palletsprojects.com/p/flask/) | controller, sensors, participant template | BSD-3-Clause |
| [Flask-HTTPAuth](https://github.com/miguelgrinberg/Flask-HTTPAuth) | controller requirements | MIT |
| [Flask-RESTX](https://github.com/python-restx/flask-restx) | controller requirements | BSD-3-Clause |
| [Gunicorn](https://gunicorn.org/) | controller | MIT |
| [Requests](https://requests.readthedocs.io/) | controller, sensors, dashboard, participant template, agent_hermes | Apache-2.0 |
| [FastAPI](https://fastapi.tiangolo.com/) | dashboard | MIT |
| [Uvicorn](https://www.uvicorn.org/) | dashboard | BSD-3-Clause |
| [PyYAML](https://pyyaml.org/) | deployment tooling | MIT |
| [PySNMP](https://github.com/lextudio/pysnmp) | controller and sensor container images | BSD-2-Clause |
| [pytest](https://pytest.org/) | tests | MIT |
| [pytest-cov](https://github.com/pytest-dev/pytest-cov) | tests | MIT |
| [coverage.py](https://github.com/coveragepy/coveragepy) (via pytest-cov; its JavaScript, CSS and images are included in generated `htmlcov/` reports) | tests, coverage reports | Apache-2.0 — [LICENSE](third_party_licenses/coverage.py/LICENSE.txt), [NOTICE](third_party_licenses/coverage.py/NOTICE.txt) |
| [Python](https://www.python.org/) (`python:3.11-slim` container image) | all containers | PSF-2.0; the image's Debian packages carry their own licenses |

## 8. Disclaimer of warranty and limitation of liability
The Challenge Material is provided "as is" and "as available", without warranties of any kind, whether express or implied, including but not limited to warranties of merchantability, fitness for a particular purpose, accuracy, completeness and non-infringement. `Participants` use the Challenge Material at their own risk.

To the maximum extent permitted by applicable law, Siemens AG _SHALL NOT_ be liable for any direct, indirect, incidental, special or consequential damages, or for loss of data, profits or business, arising from or in connection with the Challenge Material or its use. This limitation does not apply to liability for intent or gross negligence, for injury to life, body or health, or where liability is mandatory under applicable law, such as the German Product Liability Act (Produkthaftungsgesetz).

## 9. Vulnerability and incident contacts
 As the software is provided as is and only for a limited time, please contact the local Siemens team at the Siemens booth or via [Discord | #siemens | HackaTUM 2026](https://discord.com/channels/1558029613941268512/1558035134182072320), provided by the HACK@TUM team. Please refrain from sending vulnerability reports or requests to official Siemens channels, as this software will be discontinued and removed.

© Siemens AG 2026
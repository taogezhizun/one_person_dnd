# Third-Party Notices and Attributions

The original `one_person_dnd` source code is licensed under the repository's [MIT License](LICENSE). The notices below cover external material and browser libraries included in this repository.

## System Reference Document 5.2.1

The adjudication logic and related research documentation adapt a bounded subset of the SRD 5.2.1 ability-check procedures. They do not implement or reproduce the full SRD.

This work includes material from the System Reference Document 5.2.1 (“SRD 5.2.1”) by Wizards of the Coast LLC, available at https://www.dndbeyond.com/srd. The SRD 5.2.1 is licensed under the Creative Commons Attribution 4.0 International License, available at https://creativecommons.org/licenses/by/4.0/legalcode.

## Bundled Browser Libraries

| Component | Version | License | Vendored file | Upstream license copy |
| --- | --- | --- | --- | --- |
| [Marked](https://github.com/markedjs/marked/tree/v12.0.2) | 12.0.2 | MIT; bundled Markdown portions under BSD 3-Clause | `src/one_person_dnd/web/static/vendor/marked.min.js` | [LICENSES/marked-12.0.2.txt](LICENSES/marked-12.0.2.txt) |
| [DOMPurify](https://github.com/cure53/DOMPurify/tree/3.4.16) | 3.4.16 | Apache-2.0 or MPL-2.0 | `src/one_person_dnd/web/static/vendor/purify-3.4.16.min.js` | [LICENSES/DOMPurify-3.4.16.txt](LICENSES/DOMPurify-3.4.16.txt) |
| [htmx](https://github.com/bigskysoftware/htmx/tree/v1.9.12) | 1.9.12 | 0BSD | `src/one_person_dnd/web/static/vendor/htmx.min.js` | [LICENSES/htmx-1.9.12.txt](LICENSES/htmx-1.9.12.txt) |
| [Lucide](https://github.com/lucide-icons/lucide/tree/0.468.0) | 0.468.0 | ISC (includes Feather-derived portions) | `src/one_person_dnd/web/static/icons.svg` (selected icons) | [LICENSES/lucide-0.468.0.txt](LICENSES/lucide-0.468.0.txt) |

These notices apply to third-party files copied into this repository. Python packages installed from `requirements.txt` retain their own upstream licenses and are not copied into this repository.

## Generated Scene Artwork

`src/one_person_dnd/web/static/images/expedition-coast.webp` was generated for this project using the built-in image generation tool on 2026-10-04. It is illustrative opening artwork, not a map or a claim about the player's saved world. The generation brief is recorded in [the redesign research](docs/research/2026-10-04-experience-harness.md).

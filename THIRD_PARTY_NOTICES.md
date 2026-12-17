# Third-Party & Creator Output License Notices

The Bunko Illustrator plugin, Visual DNA compiler, ComfyUI workflow/recipe compiler, and dual-mode halftone/cel post-processing engines are licensed under the **PolyForm Noncommercial License 1.0.0** (see [LICENSE](./LICENSE)).

To ensure user-authored character designs, illustrations, and exported EPUB books remain unencumbered for creators, runtime dependencies and user outputs maintain clean-room separation:

1. **Creator Artwork, Character Cards & EPUB Deliverables**: Visual DNA files, character cards, workflows, illustrations, and EPUB publications created by users using their own prompts and lawfully obtained model weights belong to their respective creators and are not restricted by the plugin's software license.
2. **Python Build & Runtime Dependencies**: Permissively licensed (`HPND` / `MIT` / `BSD-3-Clause`) open-source libraries including `Pillow`, `NumPy`, and optional `SciPy`.
3. **External Model Checkpoints & Custom Nodes**: ComfyUI (`GPL-3.0`, invoked strictly out-of-process over local/loopback HTTP REST API `:8188` without code linking) and user-supplied checkpoints/adapters remain subject to their respective upstream model licenses.

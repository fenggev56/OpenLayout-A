Vendored tool layer, copied unchanged from the reference flow (`Test_data/*/flow/`):

- `arraygen.py`  (medium-hard-level version, a superset of the device-level one): finger-level array
  generator. It turns a token order into DRC-correct Magic paint commands.
- `maglib.py`    headless Magic runner and `.mag` reader.
- `kl_render.py` KLayout batch renderer (`render.py` in the reference flow).

These files contain generator *code* only. They hold no design-specific layout answer (the reference
patterns live in `Test_data/*/flow/designs.py`, which OpenLayout-A never imports at agent run time).

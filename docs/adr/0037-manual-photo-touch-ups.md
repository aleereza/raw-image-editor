# ADR 0037 — Manual photo touch-ups

**Status** Accepted on 2026-12-11.

When the owner asks for a photo touch-up, the assistant starts with a full-resolution render of the original using the photo's current app recipe. This includes the selected look, the crop, and any changes the owner saves in Review.

The assistant applies and verifies the retouch locally, then creates `jpg/<photo_stem>_retouched.jpg` in the original shoot folder through `rie.fileops`. The `_retouched` suffix gives the manual copy a distinct path beside the app's usual export. The standard file protections in plan §3.5 apply.

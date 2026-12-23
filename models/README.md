# Models

No model weights are stored in this repository. Download the files below into this folder; Git ignores them.

| Role | File | Size | Download |
|---|---|---|---|
| Coder | `Inkling-2-Mini-NVFP4-MX8.basalt` | 18.3 GiB | [jesdga/Inkling-2-Mini-Basalt](https://huggingface.co/jesdga/Inkling-2-Mini-Basalt/resolve/main/Inkling-2-Mini-NVFP4-MX8.basalt) |
| Reviewer A | `Gemma-4-26B-A4B-it-NVFP4-F8.basalt` | 17.2 GiB | [jesdga/Gemma-4-Basalt](https://huggingface.co/jesdga/Gemma-4-Basalt/resolve/main/Gemma-4-26B-A4B-it-NVFP4-F8.basalt) |
| Reviewer B | `Gemma-4-12B-it-F8.basalt` | 13.4 GiB | [jesdga/Gemma-4-Basalt](https://huggingface.co/jesdga/Gemma-4-Basalt/resolve/main/Gemma-4-12B-it-F8.basalt) |
| Planned reviewer B, not usable with Basalt 0.10.0 | `Muse-Glimmer-1.5-30B-STQ-3.00bpw-Attn3.50.basalt` | 13.9 GiB | [florian862-art/Muse-Glimmer-1.5-30B-STQ-Basalt](https://huggingface.co/florian862-art/Muse-Glimmer-1.5-30B-STQ-Basalt/resolve/main/Muse-Glimmer-1.5-30B-STQ-3.00bpw-Attn3.50.basalt) |

All three repositories stated the Apache 2.0 license on 2026-12-23. Published SHA-256 sums on that date:

```text
28ec70723feaa037942a02f55b9d5e898276f3e62a3b1fa083745f932a041b99  Inkling-2-Mini-NVFP4-MX8.basalt
47b5c5a4fcabee663544a4a6b1f7551bfe780b4925b02b6f1cd0ff5ae8e2db9d  Gemma-4-26B-A4B-it-NVFP4-F8.basalt
d6d9f4bcf403670d2de631fb151ddc48d4d4dc3308c34c98248938675188d2b8  Gemma-4-12B-it-F8.basalt
5331df43e820378e271b54d5f964c0a4f6859ce45cc21c9a21c9a3fdf40182ed  Muse-Glimmer-1.5-30B-STQ-3.00bpw-Attn3.50.basalt
```

## Running them

The files are for [Basalt](https://github.com/jesdga95/basalt) 0.10.0 and an NVIDIA GPU that it supports. From the repository root:

```text
basalt serve --config models/basalt_config.managed.json
python -m systemfactory serve --config models/system-factory.managed.json
```

The two configurations were measured on one machine: 16 GB of VRAM and 32 GB of RAM ([report](../docs/v2/FIRST_REAL_SESSION.md)). `footprint`, `load_ram_mib` and `load_seconds` are measurements of that machine; measure again on another one. Why these models: [model selection](../docs/v2/MODEL_SELECTION.md).

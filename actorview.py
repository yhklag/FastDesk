"""Optional offline grounding for microsoft/GUI-Actor-2B-Qwen2-VL (no remote model code).

The caller needs a separate Python environment with torch, transformers 5, accelerate,
safetensors and Pillow. The worker accepts one local image, emits points, then exits.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys


# Pinned to Hugging Face commit 8f87b366d004425a9823502553e2097c71116ece.
_DIGEST = "63c798ba4fe73c9a92c4d15fa58ca9739774d83bfcd7911d5d2c58310fbd9146"


def _local(name):
    path = Path(os.environ.get(name, ""))
    if not path.is_absolute() or str(path).startswith(("//", "\\\\")) or path.resolve() != path:
        raise ValueError("Expected an absolute local path for " + name)
    return path


def locate(image, target, size):
    python = _local("FASTDESK_ACTOR_PYTHON")
    root = _local("FASTDESK_ACTOR_MODEL")
    device = os.environ.get("FASTDESK_ACTOR_DEVICE", "cpu")
    if device not in ("cpu", "cuda") or python.name.lower() != "python.exe" or not python.is_file():
        raise ValueError("Expected CPU or CUDA and a dedicated local Python interpreter")
    model = root / "model.safetensors"
    if not model.is_file() or model.resolve() != model or model.stat().st_size != 4454990312:
        raise ValueError("Expected the complete GUI-Actor 2B checkpoint")
    # Torch calls getpass.getuser during import, which needs USERNAME on Windows.
    keys = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERNAME", "USERPROFILE")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    env.update(PATH=os.pathsep.join((str(python.parent), str(Path(env["SYSTEMROOT"]) / "System32"))),
               HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", OMP_NUM_THREADS="4",
               CUDA_VISIBLE_DEVICES="0" if device == "cuda" else "-1")
    body = io.BytesIO()
    body.write(json.dumps(target).encode() + b"\n")
    image.info.clear()
    image.save(body, "PNG")
    result = subprocess.run([python, "-IB", Path(__file__).resolve(), root, device], env=env,
                            input=body.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
                            timeout=60, check=True)
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or len(rows) > 3:
        raise ValueError("Invalid GUI-Actor output")
    return [(int(x * size[0]), int(y * size[1])) for x, y in rows if 0 <= x < 1 and 0 <= y < 1]


def _load(root, device):
    from accelerate import init_empty_weights
    from safetensors import safe_open
    from torch import nn
    from transformers import Qwen2VLConfig, Qwen2VLModel, Qwen2VLProcessor

    weights = root / "model.safetensors"
    with weights.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != _DIGEST:
            raise ValueError("Unexpected GUI-Actor checkpoint")
    cfg = Qwen2VLConfig.from_pretrained(root, local_files_only=True)
    processor = Qwen2VLProcessor.from_pretrained(root, local_files_only=True)
    dim = cfg.text_config.hidden_size
    with init_empty_weights(include_buffers=False):
        backbone = Qwen2VLModel(cfg)
        head = nn.Module()
        head.self_attention = nn.MultiheadAttention(dim, 8, batch_first=True)
        head.layer_norm = nn.LayerNorm(dim)
        for name in ("projection_enc", "projection_dec"):
            head.add_module(name, nn.Sequential(nn.Linear(dim, dim), nn.GELU(), nn.Linear(dim, dim)))
    language, pointer = {}, {}
    with safe_open(str(weights), framework="pt", device="cpu") as source:
        for key in source.keys():
            if key.startswith("multi_patch_pointer_head."):
                pointer[key.split(".", 1)[1]] = source.get_tensor(key)
            else:
                language[key.replace("model.", "language_model.", 1)] = source.get_tensor(key)
    backbone.load_state_dict(language, assign=True)
    head.load_state_dict(pointer, assign=True)
    return backbone.eval().to(device), head.eval().to(device), processor


def _predict(image, target, backbone, head, processor):
    import torch

    # Fixed pointer pad from the model's protocol. No generated code is run.
    prompt = ("<|im_start|>system\nLocate the requested GUI element for a click.<|im_end|>\n"
              "<|im_start|>user\n<|vision_start|><|image_pad|><|vision_end|>" + target +
              "<|im_end|>\n<|im_start|>assistant<|recipient|>os\n"
              "pyautogui.click(<|pointer_start|><|pointer_pad|><|pointer_end|>)")
    batch = processor(text=[prompt], images=[image], return_tensors="pt").to(backbone.device)
    with torch.inference_mode():
        result = backbone(**batch, output_hidden_states=True, use_cache=False)
        ids = batch.input_ids[0]
        patches = result.hidden_states[0][:, ids == backbone.config.image_token_id]
        query = result.last_hidden_state[0, ids == backbone.config.pointer_pad_token_id]
        if len(query) != 1:
            raise ValueError("Expected a single pointer")
        context = head.self_attention(patches, patches, patches, need_weights=False)[0]
        keys = head.projection_enc(head.layer_norm(context + patches)[0])
        scores = (head.projection_dec(query) @ keys.T).float().flatten()
        _, height, width = batch.image_grid_thw[0].tolist()
        merge = backbone.config.vision_config.spatial_merge_size
        width, height = width // merge, height // merge
        if len(scores) != width * height or not torch.isfinite(scores).all():
            raise ValueError("Invalid attention map")
        cells = scores.topk(min(3, len(scores))).indices.tolist()
        return [[(i % width + .5) / width, (i // width + .5) / height] for i in cells]


if __name__ == "__main__":
    from PIL import Image

    instruction = json.loads(sys.stdin.buffer.readline())
    frame = Image.open(io.BytesIO(sys.stdin.buffer.read())).convert("RGB")
    print(json.dumps(_predict(frame, instruction, *_load(Path(sys.argv[1]), sys.argv[2]))))

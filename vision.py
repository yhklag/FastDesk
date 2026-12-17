"""Local PP-OCRv6 on the selected document or window only."""
import contextlib
import ctypes
import importlib.util
import os
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

_lock = threading.Lock()
_RUNTIME = Path(os.environ["LOCALAPPDATA"]) / "FastDesk" / "cuda12"


@lru_cache(maxsize=1)
def _engine():
    mode = os.environ.get("FASTDESK_OCR", "auto")
    if mode not in ("auto", "cpu"):
        raise ValueError("FASTDESK_OCR must be auto or cpu")
    torch = importlib.util.find_spec("torch") if mode == "auto" else None
    lib = Path(torch.origin).parent / "lib" if torch and torch.origin else None
    use_cuda = bool(lib and (lib / "nvrtc64_120_0.dll").is_file() and (_RUNTIME / "onnxruntime").is_dir())
    nvrtc = None
    if use_cuda:
        sys.path.insert(0, str(_RUNTIME))
        try:
            import onnxruntime as ort
        finally:
            sys.path.pop(0)
        if not Path(ort.__file__).is_relative_to(_RUNTIME):
            raise RuntimeError("Unexpected ONNX Runtime. Restart the FastDesk process.")
        with os.add_dll_directory(str(lib)), contextlib.redirect_stdout(sys.stderr):
            nvrtc = ctypes.WinDLL(str(lib / "nvrtc64_120_0.dll"))
            ort.preload_dlls(directory=str(lib))
    else:
        import onnxruntime as ort
    ort.set_default_logger_severity(3)
    import rapidocr
    models = Path(rapidocr.__file__).parent / "models"
    params = {
        "Global.log_level": "error", "Global.use_cls": False,
        "Det.model_path": str(models / "PP-OCRv6_det_small.onnx"),
        "Rec.model_path": str(models / "PP-OCRv6_rec_small.onnx"),
        "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.use_cuda": use_cuda,
        "EngineConfig.onnxruntime.cuda_ep_cfg.cudnn_conv_algo_search": "HEURISTIC",
        "EngineConfig.onnxruntime.cuda_ep_cfg.arena_extend_strategy": "kSameAsRequested",
        "EngineConfig.onnxruntime.cuda_ep_cfg.cudnn_conv_use_max_workspace": "0",
        "EngineConfig.onnxruntime.cuda_ep_cfg.gpu_mem_limit": 805306368,
    }
    engine = rapidocr.RapidOCR(params=params)
    engine._nvrtc = nvrtc
    return engine


def recognize(image):
    with _lock:
        start = time.perf_counter()
        engine = _engine()
        result = engine(image)
        providers = [stage.session.session.get_providers()[0]
                     for stage in (engine.text_det, engine.text_rec)]
        rows = []
        if result.txts:
            for text, score, box in zip(result.txts, result.scores, result.boxes, strict=True):
                if score >= 0.7:
                    rows.append({"text": text, "score": round(float(score), 3),
                                 "box": box.astype(int).tolist()})
        return {"providers": providers, "lines": rows[:80], "truncated": len(rows) > 80,
                "elapsed_ms": round(1000 * (time.perf_counter() - start), 2)}

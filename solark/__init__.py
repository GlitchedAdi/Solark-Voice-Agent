"""Solark: a voice assistant that can operate this PC."""
import os
import sys
from functools import lru_cache
from pathlib import Path

# On a PC with an NVIDIA card, setup.ps1 puts a build of onnxruntime here that can use the card. It has to be found
# before the normal one, which other packages insist on having installed.
GPU = Path(sys.prefix) / "gpu"
if (GPU / "onnxruntime").is_dir():
    sys.path.insert(0, str(GPU))


@lru_cache(maxsize=1)
def add_cuda_dlls() -> None:
    """Let Windows find the NVIDIA libraries that were installed as Python packages."""
    for base in (GPU, Path(sys.prefix) / "Lib" / "site-packages"):
        for folder in (base / "nvidia").glob("*/bin"):
            os.add_dll_directory(str(folder))
            os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"

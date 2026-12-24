"""Read GPU capacity and explicitly release only the selected test model."""
import json
import subprocess
from urllib.request import Request, urlopen


def gpu_memory():
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
            text=True, timeout=5,
        )
        total, used, free = [int(value.strip()) for value in output.strip().splitlines()[0].split(",")]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        raise RuntimeError("Cannot verify free VRAM; no model will be loaded.") from error
    return {"total_mib": total, "used_mib": used, "free_mib": free}


def resident_models(base_url):
    with urlopen(base_url.rstrip('/') + '/api/ps', timeout=5) as response:
        return json.load(response).get('models', [])


def check_capacity(min_free_mib=22528):
    memory = gpu_memory()
    free = memory['free_mib']
    if min_free_mib <= 0:
        raise ValueError("Minimum free VRAM must be positive.")
    if free < min_free_mib:
        raise RuntimeError(f"Insufficient VRAM: {free} MiB free, {min_free_mib} MiB required. No model loaded; existing workloads left running.")
    return {**memory, "required_free_mib": min_free_mib}


def unload_model(base_url, model):
    base_url = base_url.rstrip("/")
    request = Request(base_url + "/api/generate", data=json.dumps({"model": model, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        json.load(response)
    with urlopen(base_url + "/api/ps", timeout=5) as response:
        residents = json.load(response).get("models", [])
    remaining = [item for item in residents if item.get("name") == model or item.get("model") == model]
    if remaining:
        raise RuntimeError(f"Unload verification failed: {model} is still resident.")
    return {"model": model, "unloaded": True, "other_resident_models": [item.get("name") for item in residents]}

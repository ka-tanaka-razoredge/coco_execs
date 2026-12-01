import base64
import os
import requests

STABLE_DIFFUSION_URL = "http://localhost:7860/sdapi/v1/txt2img"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def generate_image(prompt: str, filename: str = "generated/output.png"):

    payload = {
        "prompt": prompt,
        "steps": 20,
        "width": 512,
        "height": 512
    }

    res = requests.post(
        STABLE_DIFFUSION_URL,
        json=payload,
        timeout=600,
    )
    res.raise_for_status()

    image = res.json()["images"][0]

    os.makedirs(os.path.join(BASE_DIR, os.path.dirname(filename)), exist_ok=True)

    with open(os.path.join(BASE_DIR, filename), "wb") as f:
        f.write(base64.b64decode(image))

    return {
        "image": filename
    }

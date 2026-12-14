"""Pairwise review input without private source selection."""
import base64
import io

from experiments.critic_001.visual import sheets

TASK = "请独立评审这两部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。"


def overview(films):
    blocks = [{"type": "text", "text": TASK}]
    for label, film in films.items():
        pages, _ = sheets(film.video, label, 3)
        for page in pages:
            stream = io.BytesIO()
            page.save(stream, "JPEG", quality=94, subsampling=0)
            url = "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
            blocks.append({"type": "image_url", "image_url": {"url": url}})
    return blocks

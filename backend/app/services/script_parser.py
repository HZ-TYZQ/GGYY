import re

from ..schemas import Line
from ..store import require

HEADER = re.compile(
    r"^([^()（）【】\[\]：:]+?)(?:[(（]([^()（）]+)[)）])?(?:[【\[]([^【】\[\]]+)[】\]])?\s*[:：]\s*(.+)$"
)


def parse(text, characters):
    lines = []
    warnings = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        prefix = f"第 {number} 行："
        match = HEADER.fullmatch(raw.strip())
        require(match, prefix + "请使用 角色(音色)[情绪]：台词", 422)
        speaker, voice, emotion, body = match.groups()
        options = [c for c in characters if c.name == speaker.strip()]
        require(len(options) == 1, prefix + "角色不存在或重名", 422)
        c = options[0]
        vid = c.default_voice_id
        if voice:
            ids = [key for key, v in c.voices.items() if v.name == voice.strip()]
            require(len(ids) == 1, prefix + "音色不存在或重名", 422)
            vid = ids[0]
        eid = None
        if emotion:
            ids = [
                key
                for key, e in c.emotions.items()
                if e.label == emotion.strip() or key == emotion.strip()
            ]
            require(len(ids) <= 1, prefix + "情绪名称不唯一", 422)
            if ids:
                eid = ids[0]
            else:
                warnings.append(prefix + "未知情绪，已使用中性")
        lines.append(Line(speaker=c.id, text=body, voice_preset=vid, emotion=eid))
    require(lines, "未找到台词", 422)
    return {"lines": lines, "warnings": warnings}


def serialize(project, characters):
    result = []
    for line in project.lines:
        c = characters[line.speaker]
        v = c.voices.get(line.voice_preset)
        e = c.emotions.get(line.emotion)
        result.append(
            c.name
            + (f"({v.name})" if v else "")
            + (f"[{e.label}]" if e else "")
            + "："
            + line.text
        )
    return "\n".join(result)

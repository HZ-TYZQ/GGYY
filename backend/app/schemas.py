import re
from typing import Annotated, Literal
from uuid import uuid4

import httpx
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def uid():
    return uuid4().hex


def check_id(value: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value) or re.fullmatch(
        r"con|prn|aux|nul|(?:com|lpt)[0-9]", value, re.IGNORECASE
    ):
        raise ValueError("非法标识符")
    return value


Id = Annotated[str, AfterValidator(check_id)]
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Engine = Literal["manual", "gpt_sovits_v5", "indextts_25", "voxcpm2", "http_api"]
RESOLUTIONS = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "4k": (3840, 2160),
    "vertical_1080p": (1080, 1920),
}


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )


class Document(Model):
    schema_version: Literal[1] = 1
    revision: int = Field(1, ge=1)


class Stage(Model):
    resolution: Literal["720p", "1080p", "4k", "vertical_1080p"] = "1080p"
    fps: Literal[30, 60] = 30
    background: Literal["studio", "green", "solid", "transparent"] = "studio"
    color: str = Field("#1d2843", pattern="^#[0-9a-fA-F]{6}$")
    format: Literal["mp4", "mov", "webm"] = "mp4"

    @model_validator(mode="after")
    def compatible(self):
        if (self.format == "mp4") == (self.background == "transparent"):
            raise ValueError("透明背景请选择 WebM 或 MOV，不透明背景请选择 MP4")
        return self


class Registration(Model):
    engine_id: Engine
    root_path: str
    python_path: str
    ownership: Literal["external", "managed"]
    status: Literal["pending_test", "ready"] = "pending_test"
    verified_at: str | None = None
    fingerprint: Digest | None = None


class TTSSettings(Model):
    engines: dict[Id, Registration] = {}
    pending: dict[Id, Registration] = {}
    default_selected: bool = False


class HTTPService(Model):
    endpoint: str = Field(min_length=1, max_length=2048)
    model: Name
    version: Name
    left_voice: Name
    right_voice: Name

    @model_validator(mode="after")
    def validate_url(self):
        try:
            url = httpx.URL(self.endpoint)
        except httpx.InvalidURL:
            raise ValueError("服务地址无效")
        if (
            not url.host
            or url.userinfo
            or url.query
            or url.fragment
            or any(c in self.endpoint for c in ("?", "#", "\\", "@"))
        ):
            raise ValueError("请使用不含密码、查询参数和片段的服务地址")
        if url.scheme != "https" and not (
            url.scheme == "http" and url.host in {"127.0.0.1", "::1", "localhost"}
        ):
            raise ValueError("远程服务请使用 HTTPS，本机可使用 HTTP")
        return self


class Settings(Document):
    http_api: HTTPService | None = None
    tts: TTSSettings = Field(default_factory=TTSSettings)
    default_engine: Engine = "manual"
    render: Stage = Field(default_factory=Stage)
    gpu_mode: Literal["auto", "hardware", "swiftshader"] = "auto"
    mirror: Literal["auto", "cn", "global"] = "auto"


class Emotion(Model):
    label: Name
    expression_files: list[str] = []
    params: dict[str, float] = {}


class Consent(Model):
    confirmed: Literal[True]
    policy_version: Literal[1] = 1
    confirmed_at: str


class Voice(Model):
    name: Name
    reference_sha256: Digest
    prompt_text: str
    prompt_lang: str = "all_zh"
    consent: Consent


class Character(Document):
    id: Id = Field(default_factory=uid)
    name: Name
    model_file: str
    mouth_param: str = "ParamMouthOpenY"
    mouth_max: float = Field(1, gt=0, le=10)
    emotions: dict[Id, Emotion] = {}
    voices: dict[Id, Voice] = {}
    default_voice_id: Id | None = None
    expressions: list[str] = []
    motions: list[str] = []
    parameters: dict[str, str] = {}
    hotkeys: dict[str, str] = {}
    warnings: list[str] = []


class Slot(Model):
    character_id: Id
    x: float = Field(ge=0, le=1)
    y: float = Field(1, ge=0, le=2)
    scale: float = Field(1.85, gt=0, le=10)
    z_index: int = 0
    mouth_max: float | None = Field(None, gt=0, le=10)


class Cast(Model):
    left: Slot
    right: Slot


class Line(Model):
    id: Id = Field(default_factory=uid)
    speaker: Id
    text: str = Field(max_length=5000)
    emotion: Id | None = None
    audio_source: Literal["tts", "manual"] = "tts"
    voice_preset: Id | None = None
    voice_emotion: Id | None = None
    text_lang: str = "all_zh"
    seed: int = Field(42, ge=0, lt=2**31)
    inference: dict = {}
    import_sha256: Digest | None = None
    pause_after_ms: int = Field(350, ge=0, le=600000)


class Project(Document):
    id: Id = Field(default_factory=uid)
    title: Name
    engine_id: Engine = "manual"
    cast: Cast
    stage: Stage = Field(default_factory=Stage)
    intro_ms: int = Field(500, ge=0, le=600000)
    outro_ms: int = Field(800, ge=0, le=600000)
    lines: list[Line] = []

    @model_validator(mode="after")
    def references(self):
        ids = {self.cast.left.character_id, self.cast.right.character_id}
        if len(ids) != 2 or any(line.speaker not in ids for line in self.lines):
            raise ValueError("请选择两个不同的角色，台词必须属于当前阵容")
        if len({line.id.lower() for line in self.lines}) != len(self.lines):
            raise ValueError("台词 ID 重复")
        return self

from typing import Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class ScanRequest(BaseModel):
    folder_path: str


class PoseIn(BaseModel):
    file: str
    name: str = "idle"


class BackgroundIn(BaseModel):
    file: str
    name: str = ""
    time_slot: str = "SIANG"
    description: str = ""
    event_json: str = "{}"

    @field_validator("event_json")
    @classmethod
    def _check_event_json(cls, v, info):
        from uploader.suggest import normalize_event_json
        label = ""
        try:
            label = (info.data or {}).get("name", "") or (info.data or {}).get("file", "")
        except Exception:
            pass
        try:
            return normalize_event_json(v, label)
        except ValueError as e:
            raise ValueError(str(e))


class CharacterIn(BaseModel):
    name: str = Field(default="", max_length=80)
    full_name: str = Field(default="", max_length=120)
    npc_code: str = Field(default="", max_length=40)
    status: str = "inactive"
    avatar_path: str = ""
    personality: str = Field(default="", max_length=2000)
    speaking_style: str = Field(default="", max_length=2000)
    world_context: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        v = (v or "").strip()
        if len(v) > 80:
            raise ValueError("name maksimal 80 karakter")
        return v


class RunRequest(BaseModel):
    folder_path: str = ""
    character: CharacterIn
    poses: List[PoseIn] = Field(default_factory=list)
    backgrounds: List[BackgroundIn] = Field(default_factory=list)
    headless: bool = False
    account: int = 1  # 1 atau 2, sesuai pilihan akun di UI
    browser: str = ""  # "" = ikut BROWSER_ENGINE, atau "chromium"/"firefox"
    reuse_existing: bool = False  # True = pakai karakter existing bila npc_code sudah ada
    resume_job_id: str = ""  # isi job_id sebelumnya untuk lanjutkan pose/bg yang belum done


class SuggestBgIn(BaseModel):
    file: str
    filename: str = ""
    time_slot: str = "SIANG"


class SuggestRequest(BaseModel):
    folder_path: str = ""
    folder_name: str = ""
    group: str = ""
    name: str = ""  # otoritatif dari user, tidak dioverwrite
    full_name: str = ""  # otoritatif dari user, tidak dioverwrite
    anime: str = ""  # asal anime, jadi konteks generate
    backgrounds: List[SuggestBgIn] = Field(default_factory=list)

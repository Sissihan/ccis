# -*- coding: utf-8 -*-
"""CCIS 置信铃盾原型 —— 配置与常量。"""
from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("CCIS_DB", BASE_DIR / "data" / "ccis.db"))

APP_NAME = "置信铃盾"
APP_NAME_EN = "CCIS"
TECH_NAME = "置信协同拦截系统"
TECH_NAME_EN = "Confidence-based Collaborative Interception System"

# 置信度引擎参数（原型经验值，正式版应按合法样本标定）
N_THRESHOLD = int(os.getenv("CCIS_N_THRESHOLD", "5"))
T_BLOCK = float(os.getenv("CCIS_T_BLOCK", "40"))
T_SUSPECT = float(os.getenv("CCIS_T_SUSPECT", "70"))
REP_INIT = 100.0
REP_DECAY_PER_HOUR = float(os.getenv("CCIS_REP_DECAY", "2.0"))
H_THRESHOLD = float(os.getenv("CCIS_H_THRESHOLD", "0.55"))
CONSISTENCY_THRESHOLD = float(os.getenv("CCIS_CONSISTENCY", "0.70"))
K_REGION = 20
K_TIME = 8
K_CARRIER = 3
COOLDOWN_SECONDS = int(os.getenv("CCIS_COOLDOWN_SECONDS", "300"))
TOKEN_QUOTA_PER_SESSION = int(os.getenv("CCIS_TOKEN_QUOTA", "20"))
TOKEN_TTL_SECONDS = int(os.getenv("CCIS_TOKEN_TTL", "86400"))

MARK_WEIGHTS = {
    "fraud": 30.0,
    "sales": 10.0,
    "one_ring": 15.0,
    "other": 5.0,
}
MARK_LABELS = {
    "fraud": "诈骗",
    "sales": "推销",
    "one_ring": "响一声",
    "other": "其他",
}
STATE_LABELS = {
    "NORMAL": "正常",
    "SUSPECT": "疑似",
    "BLOCKED": "确认拦截",
    "COOLDOWN": "冷却中",
}

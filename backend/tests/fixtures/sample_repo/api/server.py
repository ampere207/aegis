"""Intentionally vulnerable FastAPI service used by Aegis tests. Do not deploy."""
import hashlib
import subprocess

import requests
from fastapi import APIRouter, Depends, FastAPI

app = FastAPI()
router = APIRouter()
API_SECRET = "s3cr3t-Value-9921"


def get_current_user(token: str = ""):
    return {"id": 1}


def run_cmd(cmd: str):
    return subprocess.run(cmd, shell=True)


def load_user(cursor, user_id):
    cursor.execute(f"SELECT * FROM users WHERE id = {user_id}")
    return cursor.fetchone()


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/exec")
def execute(cmd: str):
    return run_cmd(cmd)


@app.get("/users/{user_id}")
def get_user(user_id: int, cursor=None):
    return load_user(cursor, user_id)


@router.delete("/admin/users/{user_id}")
def delete_user(user_id: int, user=Depends(get_current_user), db=None):
    db.execute("DELETE FROM users WHERE id = :id", {"id": user_id})
    db.commit()


def checksum(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def fetch_profile(url: str):
    return requests.get(url, verify=False)


def save_user(db, data):
    db.execute("UPDATE users SET name = :name", data)


@app.put("/users/{user_id}")
def update_user(user_id: int, db=None):
    return save_user(db, {"name": "x"})


@app.patch("/admin/users/{user_id}")
def admin_update_user(user_id: int, user=Depends(get_current_user), db=None):
    return save_user(db, {"name": "x"})

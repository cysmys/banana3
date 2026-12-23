"""桌面与 Web 共用的对话请求数据构造，不依赖 UI。"""


def build_chat_payload(model: str, messages: list[dict], extra_params: dict | None = None) -> dict:
    payload = {
        "model": model.strip() or "gemini-nano-banana-3",
        "messages": messages,
        "stream": False,
    }
    if extra_params:
        payload.update(extra_params)
    return payload

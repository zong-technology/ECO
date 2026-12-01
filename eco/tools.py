from pydantic import ValidationError

from .models import InvalidToolCall
from .settings import TaskDetails

CREATE_TASK = "create_local_task"
CREATE_TASK_SPEC = {
    "type": "function",
    "function": {
        "name": CREATE_TASK,
        "description": (
            "根据当前用户消息明确提出的需求，提议新增一条本机待办。确认前不会创建。"
            "只填写用户明确提供的信息。截止日期使用 YYYY-MM-DD，提醒时间须带时区。"
            "日期或时区不明确时先询问。不要从历史或记忆推断待办详情。"
        ),
        "parameters": TaskDetails.model_json_schema(),
    },
}


def validate_task_call(call, model_key):
    if call.name != CREATE_TASK:
        raise InvalidToolCall("本轮只允许提议新增本机待办")
    try:
        details = TaskDetails.model_validate_json(call.arguments, strict=True)
    except (ValidationError, OverflowError):
        raise InvalidToolCall("待办提议的标题、日期或提醒时间无效，可重新提议或手动新建待办") from None
    if len(model_key) >= 8 and (model_key in details.title or model_key in details.notes):
        raise InvalidToolCall("待办提议包含模型凭证，已拦截")
    return details.model_dump(mode="json")

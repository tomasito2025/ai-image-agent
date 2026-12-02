import re
SENSITIVE = re.compile(r"(?i)(password|passwd|token|authorization|cookie|workerid|hitid|assignmentid|session)[=:][^\s&]+")
def sanitize(value: str) -> str:
    value = SENSITIVE.sub(lambda m: m.group(1)+"=<redacted>", value or "")
    return re.sub(r"(?i)([?&](?:token|session|workerId|hitId|assignmentId)=[^&]*)", "", value)

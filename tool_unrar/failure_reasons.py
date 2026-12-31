"""根据明确诊断给出失败类别，无法确认时保留原始原因。"""


def classify_failure(message: str):
    text = str(message).casefold()
    patterns = (
        ("conflict", "同名文件冲突", ("同名文件已跳过", "同名冲突", "包内重名")),
        ("changed", "源文件已变化", ("分卷在解压期间发生变化", "源文件在解压期间发生变化")),
        ("space", "空间不足", ("no space", "disk full", "not enough space", "空间不足", "磁盘已满")),
        ("permission", "权限或文件占用", ("access denied", "permission denied", "拒绝访问", "权限", "being used", "占用")),
        ("volume", "缺少分卷或下载不完整", ("missing volume", "unexpected end", "缺少分卷", "next volume", "未找到分卷")),
        ("password", "密码未通过或压缩包损坏", ("password", "密码", "wrong pass")),
        ("damaged", "压缩包损坏或格式不支持", ("crc failed", "data error", "cannot open", "损坏", "not archive", "is not archive")),
        ("missing", "源文件不存在", ("no such file", "不存在", "cannot find", "找不到")),
    )
    for code, label, markers in patterns:
        if any(marker in text for marker in markers):
            return {"code": code, "label": label}
    return {"code": "other", "label": "其他错误，请查看详细原因"}

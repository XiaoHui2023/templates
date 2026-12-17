from __future__ import annotations

class SchemaErrorText:
    """用户配置校验报错文本的统一格式入口。"""

    @staticmethod
    def field(name: str) -> str:
        return f"'{name}'"

    @classmethod
    def fields(cls, *names: str) -> str:
        return " 或 ".join(cls.field(name) for name in names)


ERR = SchemaErrorText()

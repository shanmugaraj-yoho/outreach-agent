import json
from enum import Enum
from pathlib import Path
from typing import Callable, Any


class RiskLevel(str, Enum):
    READ = "READ"
    WRITE = "WRITE"
    EXECUTE = "EXECUTE"


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, dict[str, Any]] = {}

    def register(self, name: str, risk_level: RiskLevel, description: str):
        def decorator(func: Callable):
            self._tools[name] = {
                "name": name,
                "func": func,
                "risk_level": risk_level,
                "description": description,
            }
            return func
        return decorator

    def get_tool(self, name: str) -> dict[str, Any]:
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' is not registered.")
        return self._tools[name]

    def execute(self, name: str, *args, **kwargs) -> Any:
        tool = self.get_tool(name)
        return tool["func"](*args, **kwargs)

    def list_tools(self) -> list[dict[str, str]]:
        return [
            {
                "name": t["name"],
                "risk_level": t["risk_level"].value,
                "description": t["description"],
            }
            for t in self._tools.values()
        ]


registry = ToolRegistry()
DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "company_info.json"


@registry.register(
    name="search_company",
    risk_level=RiskLevel.READ,
    description="Searches mock web data for a company's recent news, products, and pain points.",
)
def search_company(name: str) -> dict:
    with open(DATA_PATH, mode="r", encoding="utf-8") as f:
        db = json.load(f)

    # Case-insensitive lookup
    for company_key, info in db.items():
        if company_key.lower() == name.strip().lower():
            return info

    return {
        "news": [],
        "products": [],
        "pain_points": [],
    }

from database import OutreachDB

@registry.register(
    name="send_email",
    risk_level=RiskLevel.WRITE,
    description="Sends an APPROVED email draft via mock outbox and logs the activity in crm_activities.",
)
def send_email(draft_id: int) -> bool:
    db = OutreachDB()
    return db.send_and_log_crm(draft_id)

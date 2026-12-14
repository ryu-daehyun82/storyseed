import re
from sqlalchemy.orm import Session
from app.models.ops import PromptVersion

VARIABLE_PATTERN = re.compile(r"\{\{(\w+)\}\}")

class PromptNotFoundError(Exception):
    pass

class MissingVariableError(Exception):
    pass

class PromptService:
    def __init__(self, db: Session):
        self.db = db

    def get_active(self, engine: str, name: str) -> PromptVersion:
        pv = self.db.query(PromptVersion).filter(
            PromptVersion.engine == engine,
            PromptVersion.name == name,
            PromptVersion.is_active == True
        ).first()
        if pv is None:
            raise PromptNotFoundError(f"No active prompt for engine={engine} name={name}")
        return pv

    @staticmethod
    def render(template: str, variables: dict[str, str]) -> str:
        names = re.findall(r"\{\{(\w+)\}\}", template)
        missing = [name for name in names if name not in variables]
        if missing:
            raise MissingVariableError(f"Missing variables: {sorted(set(missing))}")
        return re.sub(r"\{\{(\w+)\}\}", lambda m: str(variables[m.group(1)]), template)

    def get_rendered(self, engine: str, name: str, variables: dict[str, str]) -> tuple[str, PromptVersion]:
        pv = self.get_active(engine, name)
        return self.render(pv.template, variables), pv

    def activate(self, engine: str, name: str, version: int) -> PromptVersion:
        target = self.db.query(PromptVersion).filter(
            PromptVersion.engine == engine,
            PromptVersion.name == name,
            PromptVersion.version == version
        ).first()
        if target is None:
            raise PromptNotFoundError(f"Prompt not found for engine={engine} name={name} version={version}")
        self.db.query(PromptVersion).filter(
            PromptVersion.engine == engine,
            PromptVersion.name == name
        ).update({PromptVersion.is_active: False})
        target.is_active = True
        self.db.flush()
        return target

    def register(self, engine: str, name: str, template: str, changelog: str | None = None, model_hint: str | None = None) -> PromptVersion:
        from sqlalchemy import func
        max_version = self.db.query(func.max(PromptVersion.version)).filter(
            PromptVersion.engine == engine,
            PromptVersion.name == name
        ).scalar()
        next_version = (max_version or 0) + 1
        pv = PromptVersion(
            engine=engine,
            name=name,
            version=next_version,
            template=template,
            model_hint=model_hint,
            is_active=False,
            changelog=changelog
        )
        self.db.add(pv)
        self.db.flush()
        return pv

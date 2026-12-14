import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base
from app.engines.prompts import PromptService, PromptNotFoundError, MissingVariableError
from app.services.cost_meter import record_llm_step
from app.engines.llm_router import LLMResult


@pytest.fixture
def db_session():
    """Create an in-memory SQLite database for testing."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def test_register_then_inactive(db_session):
    """Test that newly registered prompts are inactive."""
    svc = PromptService(db=db_session)

    version = svc.register("story", "outline", "Hello {{name}}")

    assert version.version == 1
    assert version.is_active is False

    with pytest.raises(PromptNotFoundError):
        svc.get_active("story", "outline")


def test_activate_and_get_active(db_session):
    """Test activating a prompt and retrieving it."""
    svc = PromptService(db=db_session)

    registered = svc.register("story", "outline", "Hello {{name}}")
    activated = svc.activate("story", "outline", 1)

    result = svc.get_active("story", "outline")

    assert result.version == 1
    assert result.is_active is True
    assert result.id == registered.id


def test_render_substitution():
    """Test template variable substitution."""
    svc = PromptService(db=None)

    rendered = svc.render(
        "Hi {{name}}, age {{age}}",
        {"name": "Kim", "age": "5"}
    )

    assert rendered == "Hi Kim, age 5"


def test_render_missing_variable():
    """Test that missing variables raise MissingVariableError."""
    svc = PromptService(db=None)

    with pytest.raises(MissingVariableError) as excinfo:
        svc.render(
            "{{name}} {{age}}",
            {"name": "Kim"}
        )

    assert "age" in str(excinfo.value)


def test_get_rendered(db_session):
    """Test getting rendered prompt with version."""
    svc = PromptService(db=db_session)

    registered = svc.register("story", "outline", "Hello {{name}}")
    svc.activate("story", "outline", 1)

    rendered_text, prompt_version = svc.get_rendered(
        "story",
        "outline",
        {"name": "Alice"}
    )

    assert rendered_text == "Hello Alice"
    assert prompt_version.version == 1
    assert prompt_version.is_active is True


def test_rollback_activate(db_session):
    """Test deactivating old versions when activating new ones."""
    svc = PromptService(db=db_session)

    v1 = svc.register("story", "outline", "v1 tpl")
    v2 = svc.register("story", "outline", "v2 tpl")

    assert v1.version == 1
    assert v2.version == 2

    svc.activate("story", "outline", 2)
    active = svc.get_active("story", "outline")
    assert active.version == 2

    svc.activate("story", "outline", 1)
    active = svc.get_active("story", "outline")
    assert active.version == 1

    # Verify only one active version exists for this engine+name
    from app.models.ops import PromptVersion
    active_count = db_session.query(PromptVersion).filter(
        PromptVersion.engine == "story",
        PromptVersion.name == "outline",
        PromptVersion.is_active == True
    ).count()
    assert active_count == 1


def test_activate_missing_raises(db_session):
    """Test that activating non-existent version raises PromptNotFoundError."""
    svc = PromptService(db=db_session)

    with pytest.raises(PromptNotFoundError):
        svc.activate("story", "outline", 99)


def test_record_llm_step_no_job(db_session):
    """Test that record_llm_step returns None when job_id is None."""
    result = LLMResult(
        text="x",
        model="m",
        tokens_in=1,
        tokens_out=2,
        cost_usd=0.001,
        latency_ms=10
    )

    outcome = record_llm_step(
        db_session,
        job_id=None,
        step_name="s",
        engine="story",
        result=result
    )

    assert outcome is None

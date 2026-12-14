import pytest
from datetime import date
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError

from app.models import (
    Base,
    User,
    Child,
    ChildProfile,
    Project,
    Artwork,
    Story,
    StoryPage,
)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def test_all_tables_created(db_session):
    inspector = inspect(db_session.get_bind())
    table_names = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "children",
        "child_profiles",
        "projects",
        "artworks",
        "voice_notes",
        "story_bibles",
        "story_bible_snapshots",
        "characters",
        "series",
        "stories",
        "story_pages",
        "illustrations",
        "audio_tracks",
        "books",
        "book_exports",
        "prompt_versions",
        "generation_jobs",
        "job_steps",
        "safety_logs",
        "child_language_snapshots",
    }
    assert table_names == expected_tables


def test_user_child_project_artwork_chain(db_session):
    user = User(email="t@e.com", display_name="부모")
    db_session.add(user)
    db_session.flush()

    child = Child(
        user_id=user.id,
        nickname="아이",
        birth_year_month=date(2020, 1, 1),
    )
    db_session.add(child)
    db_session.flush()

    project = Project(child_id=child.id)
    db_session.add(project)
    db_session.flush()

    artwork = Artwork(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="art/x.png",
        content_hash="h1",
    )
    db_session.add(artwork)
    db_session.commit()

    retrieved_user = db_session.query(User).filter(User.email == "t@e.com").first()
    assert retrieved_user is not None
    assert retrieved_user.display_name == "부모"

    retrieved_child = db_session.query(Child).filter(
        Child.user_id == user.id
    ).first()
    assert retrieved_child is not None
    assert retrieved_child.nickname == "아이"

    retrieved_project = db_session.query(Project).filter(
        Project.child_id == child.id
    ).first()
    assert retrieved_project is not None

    retrieved_artwork = db_session.query(Artwork).filter(
        Artwork.project_id == project.id
    ).first()
    assert retrieved_artwork is not None
    assert retrieved_artwork.s3_key_original == "art/x.png"
    assert retrieved_artwork.content_hash == "h1"


def test_artwork_unique_child_content_hash(db_session):
    user = User(email="test2@e.com", display_name="부모2")
    db_session.add(user)
    db_session.flush()

    child = Child(
        user_id=user.id,
        nickname="아이2",
        birth_year_month=date(2020, 1, 1),
    )
    db_session.add(child)
    db_session.flush()

    project = Project(child_id=child.id)
    db_session.add(project)
    db_session.flush()

    artwork1 = Artwork(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="art/x1.png",
        content_hash="h_duplicate",
    )
    db_session.add(artwork1)
    db_session.flush()

    artwork2 = Artwork(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="art/x2.png",
        content_hash="h_duplicate",
    )
    db_session.add(artwork2)

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_story_page_unique_page_no(db_session):
    user = User(email="test3@e.com", display_name="부모3")
    db_session.add(user)
    db_session.flush()

    child = Child(
        user_id=user.id,
        nickname="아이3",
        birth_year_month=date(2020, 1, 1),
    )
    db_session.add(child)
    db_session.flush()

    project = Project(child_id=child.id)
    db_session.add(project)
    db_session.flush()

    story = Story(
        project_id=project.id,
        title="t",
        full_text="본문",
    )
    db_session.add(story)
    db_session.flush()

    story_page1 = StoryPage(
        story_id=story.id,
        page_no=1,
        text="a",
        scene_brief={},
    )
    db_session.add(story_page1)
    db_session.flush()

    story_page2 = StoryPage(
        story_id=story.id,
        page_no=1,
        text="b",
        scene_brief={},
    )
    db_session.add(story_page2)

    with pytest.raises(IntegrityError):
        db_session.flush()

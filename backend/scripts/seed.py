import sys
from pathlib import Path
from datetime import datetime, date, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import (
    User,
    Child,
    ChildProfile,
    StoryBible,
    Character,
    PromptVersion,
)
from app.core.db import SessionLocal


def seed_database():
    session = SessionLocal()
    try:
        existing_user = session.query(User).filter(
            User.email == "demo@storyseed.dev"
        ).first()
        if existing_user:
            print("[SEED] 이미 시드됨")
            return

        print("[SEED] User 생성 중...")
        user = User(
            email="demo@storyseed.dev",
            display_name="데모 부모",
            consent_child_data_at=datetime.now(timezone.utc),
        )
        session.add(user)
        session.flush()
        print(f"[SEED] User 생성 완료 (id={user.id})")

        print("[SEED] Child 생성 중...")
        child = Child(
            user_id=user.id,
            nickname="새싹이",
            birth_year_month=date(2020, 1, 1),
        )
        session.add(child)
        session.flush()
        print(f"[SEED] Child 생성 완료 (id={child.id})")

        print("[SEED] ChildProfile 생성 중...")
        child_profile = ChildProfile(child_id=child.id)
        session.add(child_profile)
        session.flush()
        print(f"[SEED] ChildProfile 생성 완료 (child_id={child_profile.child_id})")

        print("[SEED] StoryBible 생성 중...")
        story_bible = StoryBible(child_id=child.id)
        session.add(story_bible)
        session.flush()
        print(f"[SEED] StoryBible 생성 완료 (id={story_bible.id})")

        print("[SEED] Character 생성 중...")
        character = Character(
            story_bible_id=story_bible.id,
            name="핑핑",
            kind="creature",
            canonical_desc={
                "species": "공룡",
                "color": "보라색",
                "personality": "겁이 많음",
                "likes": "딸기",
                "friend": "토끼",
                "visual": {"horns": 2, "eyes": "둥근 눈"},
            },
        )
        session.add(character)
        session.flush()
        print(f"[SEED] Character 생성 완료 (id={character.id})")

        print("[SEED] PromptVersion 생성 중...")
        prompt_version = PromptVersion(
            engine="story",
            name="story_main_ko",
            version=1,
            template="[placeholder — 태스크 11에서 ST-SYS-v5 등록]",
            is_active=True,
        )
        session.add(prompt_version)
        session.flush()
        print(f"[SEED] PromptVersion 생성 완료 (id={prompt_version.id})")

        session.commit()
        print("[SEED] 커밋 완료")

    except Exception as e:
        session.rollback()
        print(f"[SEED] 오류 발생: {e}")
        raise
    finally:
        session.close()


if __name__ == "__main__":
    seed_database()

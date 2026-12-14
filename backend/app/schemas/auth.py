import re
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator, ConfigDict


class RegisterRequest(BaseModel):
    """Schema for user registration."""
    email: EmailStr
    password: str = Field(min_length=8)
    display_name: str
    consent_child_data: bool


class UserResponse(BaseModel):
    """Schema for user response."""
    id: str
    email: str
    display_name: str
    role: str | None

    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    """Schema for token response."""
    access_token: str
    token_type: str = "bearer"
    scope: str


class LoginRequest(BaseModel):
    """Schema for user login."""
    email: str = Field(min_length=1)
    password: str


class PinRequest(BaseModel):
    """Schema for PIN request."""
    pin: str

    @field_validator("pin")
    @classmethod
    def validate_pin(cls, v: str) -> str:
        """Validate PIN is 4-6 digits."""
        if not re.match(r"^\d{4,6}$", v):
            raise ValueError("pin must be 4-6 digits")
        return v


class SignupRequest(BaseModel):
    """Schema for tester signup (name/phone/email/username/password)."""
    name: str = Field(min_length=1, max_length=50)
    phone: str
    email: EmailStr
    username: str
    password: str = Field(min_length=8)
    password_confirm: str
    consent_child_data: bool
    consent_marketing: bool = False

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        v = v.strip()
        if not re.match(r"^[0-9-]{9,20}$", v):
            raise ValueError("전화번호는 숫자와 하이픈만 9~20자로 입력해 주세요")
        return v

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v = v.strip()
        if not re.match(r"^[a-z0-9_]{4,20}$", v):
            raise ValueError("아이디는 영문 소문자·숫자·밑줄 4~20자예요")
        return v.lower()

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return str(v).lower()

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        return v.strip()

    @field_validator("consent_child_data")
    @classmethod
    def require_consent(cls, v: bool) -> bool:
        if not v:
            raise ValueError("아이 데이터 처리 동의가 필요해요")
        return v

    @model_validator(mode="after")
    def check_passwords(self) -> "SignupRequest":
        if self.password != self.password_confirm:
            raise ValueError("비밀번호가 서로 달라요")
        return self


class SignupResponse(BaseModel):
    """Schema for signup response (user info + access token)."""
    id: str
    email: str
    display_name: str
    role: str | None
    username: str | None
    phone: str | None
    access_token: str
    token_type: str = "bearer"
    scope: str

    model_config = ConfigDict(from_attributes=True)

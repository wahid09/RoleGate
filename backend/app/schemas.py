from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field


class RegisterIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class PermissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    description: str


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str
    permissions: list[PermissionOut] = []


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=50)
    description: str = ""
    permission_ids: list[int] = []


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    full_name: str
    email: EmailStr
    is_active: bool
    totp_enabled: bool
    mfa_enabled: bool
    passkey_count: int
    email_verified: bool
    created_at: datetime
    roles: list[RoleOut] = []
    org: dict | None = None

    @computed_field
    @property
    def permissions(self) -> list[str]:
        return sorted({p.code for r in self.roles for p in r.permissions})


class UserRolesIn(BaseModel):
    role_ids: list[int]


class UserActiveIn(BaseModel):
    is_active: bool

class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=72)


class UserCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    role_ids: list[int] = []
    is_active: bool = True

class VerifyIn(BaseModel):
    token: str

class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    new_password: str = Field(min_length=8, max_length=72)

class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor_id: int | None
    actor_email: str | None
    action: str
    target_type: str | None
    target_id: str | None
    detail: dict | None
    ip: str | None
    created_at: datetime


class AuditPage(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int

class LoginOut(BaseModel):
    access_token: str | None = None
    token_type: str = "bearer"
    mfa_required: bool = False
    mfa_token: str | None = None
    mfa_methods: list[str] = []


class TwoFactorSetupOut(BaseModel):
    secret: str
    otpauth_uri: str
    qr_svg: str


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class TwoFactorLoginIn(BaseModel):
    mfa_token: str
    code: str = Field(min_length=6, max_length=20)


class TwoFactorDisableIn(BaseModel):
    password: str = Field(min_length=1, max_length=72)
    code: str = Field(min_length=6, max_length=20)


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]

class PermissionIn(BaseModel):
    code: str = Field(min_length=3, max_length=100, pattern=r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_]*$")
    description: str = Field(default="", max_length=255)


class PermissionAdminOut(PermissionOut):
    builtin: bool
    roles: list[str] = []

class PasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=72)


class MfaTokenIn(BaseModel):
    mfa_token: str


class PasskeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None


class PasskeyRegisterIn(BaseModel):
    name: str = Field(default="Passkey", max_length=60)
    credential: dict


class PasskeyLoginIn(BaseModel):
    mfa_token: str
    credential: dict

class SessionOut(BaseModel):
    id: str
    user_agent: str | None
    ip: str | None
    started_at: datetime
    last_active_at: datetime
    current: bool

class UserPage(BaseModel):
    items: list[UserOut]
    total: int
    page: int
    page_size: int
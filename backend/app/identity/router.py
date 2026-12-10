from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_user
from backend.app.identity.schemas import (
    AuthResponse,
    CurrentUserResponse,
    LoginRequest,
    PasswordChangeRequest,
    RegisterRequest,
    UserSummary,
)
from backend.app.identity.security import hash_password, verify_password
from backend.app.identity.service import (
    authenticate_user,
    get_user_roles,
    issue_user_token,
    register_tenant_admin,
)
from backend.app.models import User


router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Identity"],
)


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
):
    settings = get_settings()

    if not settings.allow_tenant_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant registration is disabled",
        )

    try:
        user = register_tenant_admin(
            db=db,
            tenant_name=payload.tenant_name,
            email=str(payload.email),
            password=payload.password,
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Registration could not be completed",
        )

    token, expires_in = issue_user_token(user)

    return AuthResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserSummary(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            status=user.status,
        ),
    )


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
):
    user = authenticate_user(
        db=db,
        tenant_id=payload.tenant_id,
        email=str(payload.email),
        password=payload.password,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tenant, email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token, expires_in = issue_user_token(user)

    return AuthResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserSummary(
            id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            status=user.status,
        ),
    )


@router.get("/me", response_model=CurrentUserResponse)
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    roles = get_user_roles(
        db,
        current_user.id,
        current_user.tenant_id,
    )

    return CurrentUserResponse(
        id=current_user.id,
        tenant_id=current_user.tenant_id,
        email=current_user.email,
        status=current_user.status,
        roles=roles,
    )


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    payload: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(status_code=403, detail="Current password is incorrect")
    current_user.password_hash = hash_password(payload.new_password)
    db.commit()

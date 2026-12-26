use axum::{
    extract::{Request, State},
    http::{header, StatusCode},
    middleware::Next,
    response::Response,
};
use chrono::Utc;
use jsonwebtoken::{decode, encode, DecodingKey, EncodingKey, Header, Validation};
use nexora_domain::{UserAccount, UserRole};
use serde::{Deserialize, Serialize};
use subtle::ConstantTimeEq;

#[derive(Clone)]
pub struct AuthToken(pub String);

#[derive(Clone)]
pub struct AuthConfig {
    pub legacy_token: String,
    pub jwt_secret: String,
}

#[derive(Debug, Clone)]
pub struct AuthenticatedUser {
    pub user_id: String,
    pub username: String,
    pub role: UserRole,
    pub is_legacy_token: bool,
}

#[derive(Debug, Serialize, Deserialize)]
struct Claims {
    sub: String,
    username: String,
    role: String,
    iat: usize,
    exp: usize,
}

pub fn issue_jwt(secret: &str, user: &UserAccount) -> Result<String, jsonwebtoken::errors::Error> {
    let now = Utc::now().timestamp().max(0) as usize;
    let claims = Claims {
        sub: user.id.clone(),
        username: user.username.clone(),
        role: user.role.as_str().to_string(),
        iat: now,
        exp: now + 900, // 15-minute short-lived access token
    };
    encode(
        &Header::default(),
        &claims,
        &EncodingKey::from_secret(secret.as_bytes()),
    )
}

pub fn verify_jwt(secret: &str, token: &str) -> Option<AuthenticatedUser> {
    let data = decode::<Claims>(
        token,
        &DecodingKey::from_secret(secret.as_bytes()),
        &Validation::default(),
    )
    .ok()?;
    Some(AuthenticatedUser {
        user_id: data.claims.sub,
        username: data.claims.username,
        role: UserRole::from_str_lossy(&data.claims.role),
        is_legacy_token: false,
    })
}

pub fn verify_token(expected: &str, provided: &str) -> bool {
    let a = expected.as_bytes();
    let b = provided.as_bytes();
    if a.is_empty() || a.len() != b.len() {
        return false;
    }
    a.ct_eq(b).into()
}

/// Bearer token middleware for HTTP endpoints (accepts JWT or legacy token, including `?token=` for WS).
pub async fn require_bearer_auth(
    State(cfg): State<AuthConfig>,
    mut req: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    let header_token = req
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "));

    let query_token = req.uri().query().and_then(|q| {
        q.split('&').find_map(|pair| {
            let (k, v) = pair.split_once('=')?;
            if k == "token" { Some(v) } else { None }
        })
    });

    let provided = header_token.or(query_token).unwrap_or("");
    if provided.is_empty() {
        return Err(StatusCode::UNAUTHORIZED);
    }

    if let Some(user) = verify_jwt(&cfg.jwt_secret, provided) {
        req.extensions_mut().insert(user);
        return Ok(next.run(req).await);
    }

    if verify_token(&cfg.legacy_token, provided) {
        req.extensions_mut().insert(AuthenticatedUser {
            user_id: "default".to_string(),
            username: "local".to_string(),
            role: UserRole::Owner,
            is_legacy_token: true,
        });
        return Ok(next.run(req).await);
    }

    Err(StatusCode::UNAUTHORIZED)
}

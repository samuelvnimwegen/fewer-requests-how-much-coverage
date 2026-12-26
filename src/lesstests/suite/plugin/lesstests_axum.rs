//! Records the requests of one test while LESSTESTS_RUST_RECORD names a file. Needs axum 0.7 or newer.

use axum::body::{to_bytes, Body};
use axum::{extract::Request, middleware::Next, response::Response};

/// Add this as the last layer of the app in your tests, with `axum::middleware::from_fn`.
pub async fn record(request: Request, next: Next) -> Response {
    let Some(file) = std::env::var_os("LESSTESTS_RUST_RECORD") else {
        return next.run(request).await;
    };
    let (parts, body) = request.into_parts();
    let body = to_bytes(body, usize::MAX)
        .await
        .expect("lesstests could not read the request body");
    let row = Row::new(file, &parts.method, &parts.uri, &body);
    let (head, body) = next
        .run(Request::from_parts(parts, Body::from(body)))
        .await
        .into_parts();
    let body = to_bytes(body, usize::MAX)
        .await
        .expect("lesstests could not read the answer body");
    row.answer(head.status.as_u16(), &body);
    Response::from_parts(head, Body::from(body))
}

//! Records the requests of one test while LESSTESTS_RUST_RECORD names a file. Needs axum 0.7 or newer.

use axum::body::{to_bytes, Body, Bytes};
use axum::{extract::Request, middleware::Next, response::Response};
use std::{env, ffi::OsString, fmt::Write as _, fs::OpenOptions, io::Write as _};

struct Row {
    file: OsString,
    sent: String,
    answer: Option<(u16, Bytes)>,
}

// A panic or a dropped call also ends here. Its row has no status.
impl Drop for Row {
    fn drop(&mut self) {
        let (status, body) = self.answer.take().unwrap_or_default();
        let line = format!("{}\t{status}\t{}\n", self.sent, hex(&body));
        let mut file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.file)
            .expect("lesstests file");
        file.write_all(line.as_bytes()).expect("lesstests row");
    }
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::new(), |mut text, byte| {
        let _ = write!(text, "{byte:02x}");
        text
    })
}

/// Add this as the last layer of the app in your tests, with `axum::middleware::from_fn`.
pub async fn record(request: Request, next: Next) -> Response {
    let Some(file) = env::var_os("LESSTESTS_RUST_RECORD") else {
        return next.run(request).await;
    };
    let (parts, body) = request.into_parts();
    let body = to_bytes(body, usize::MAX)
        .await
        .expect("lesstests could not read the request body");
    let sent = format!("{}\t{}\t{}", parts.method, parts.uri, hex(&body));
    let mut row = Row {
        file,
        sent,
        answer: None,
    };
    let (head, body) = next
        .run(Request::from_parts(parts, Body::from(body)))
        .await
        .into_parts();
    let body = to_bytes(body, usize::MAX)
        .await
        .expect("lesstests could not read the answer body");
    row.answer = Some((head.status.as_u16(), body.clone()));
    Response::from_parts(head, Body::from(body))
}

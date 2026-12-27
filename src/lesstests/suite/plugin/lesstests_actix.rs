//! Records the requests of one test while LESSTESTS_RUST_RECORD names a file. Needs actix-web 4.9 or newer.

use actix_web::body::{to_bytes, BoxBody, MessageBody};
use actix_web::dev::{ServiceRequest, ServiceResponse};
use actix_web::{middleware::Next, test::TestRequest, web, Error};

/// Add this as the last `wrap` of the app in your tests, with `actix_web::middleware::from_fn`.
pub async fn record<B: MessageBody + 'static>(
    mut request: ServiceRequest,
    next: Next<B>,
) -> Result<ServiceResponse<BoxBody>, Error> {
    let Some(file) = std::env::var_os("LESSTESTS_RUST_RECORD") else {
        return Ok(next.call(request).await?.map_into_boxed_body());
    };
    let payload = request.extract::<web::Payload>().await?;
    let body = payload
        .to_bytes_limited(usize::MAX)
        .await
        .expect("there is no limit")
        .expect("lesstests could not read the request body");
    let row = Row::new(file, request.method(), request.uri(), &body);
    let copy = TestRequest::default().set_payload(body);
    request.set_payload(copy.to_request().take_payload());
    let response = match next.call(request).await {
        Ok(response) => response.map_into_boxed_body(),
        Err(error) => {
            // A real server sends this answer when a middleware returns an error.
            let (head, body) = error.error_response().into_parts();
            let body = to_bytes(body).await.unwrap_or_default();
            row.answer(head.status().as_u16(), &body);
            return Err(error);
        }
    };
    let (request, response) = response.into_parts();
    let (head, body) = response.into_parts();
    let body = to_bytes(body)
        .await
        .expect("lesstests could not read the answer body");
    row.answer(head.status().as_u16(), &body);
    Ok(ServiceResponse::new(
        request,
        head.set_body(BoxBody::new(body)),
    ))
}

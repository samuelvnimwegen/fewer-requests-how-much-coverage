package client;

import io.restassured.filter.log.RequestLoggingFilter;
import io.restassured.filter.log.ResponseLoggingFilter;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import io.restassured.specification.RequestSpecification;

import java.io.File;
import java.util.Map;

import static config.RestfulBookerAPI.BASE_URL;
import static io.restassured.RestAssured.given;

public abstract class RestAssuredClient {

    String baseUrl = BASE_URL;
    RequestSpecification httpRequest;

    public Response get(String path, Map<String, Object> params, Map<String, Object> headers) {
        setHttpRequest(params, headers, null);
        return httpRequest.get(path);
    }


    public Response post(String path, Map<String, Object> params, Map<String, Object> headers, Object data) {
        setHttpRequest(params, headers, data);
        return httpRequest.post(path);
    }


    public Response put(String path, Map<String, Object> params, Map<String, Object> headers, Object data) {
        setHttpRequest(params, headers, data);
        return httpRequest.put(path);
    }


    public Response delete(String path, Map<String, Object> params, Map<String, Object> headers, Object data) {
        setHttpRequest(params, headers, data);
        return httpRequest.delete(path);
    }

    public Response patch(String path, Map<String, Object> params, Map<String, Object> headers, Object data) {
        setHttpRequest(params, headers, data);
        return httpRequest.patch(path);
    }


    public File getFile(String filename) {
        File file = new File("src/test/java/data/" + filename);
        if (!file.exists()) {
            throw new IllegalArgumentException("File not found: " + filename);
        }
        return file;
    }

    private void setHttpRequest(Map<String, Object> params, Map<String, Object> headers, Object data) {
        if (httpRequest == null) {
            httpRequest = given()
                    .filters(new RequestLoggingFilter(), new ResponseLoggingFilter())
                    .baseUri(baseUrl);
        }

        if (headers == null || !headers.containsKey("Content-Type")) {
            httpRequest.contentType(ContentType.JSON);
        }

        if (params != null) {
            httpRequest.queryParams(params);
        }

        if (headers != null) {
            httpRequest.headers(headers);
        }

        if (data != null) {
            if (data instanceof File) {
                httpRequest.contentType(ContentType.MULTIPART).multiPart("file", (File) data);
            } else {
                httpRequest.body(data);
            }
        }
    }
}

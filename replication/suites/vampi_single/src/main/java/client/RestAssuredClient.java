package client;

import io.restassured.RestAssured;
import io.restassured.response.Response;
import io.restassured.specification.RequestSpecification;

import java.util.Map;

import static client.APIConstant.BASE_URL;
//import static client.APIConstant.BASE_URL_AUTH;

public abstract class RestAssuredClient {

    RequestSpecification httpRequest;

    public Response get(String path, Map<String, Object> params, Map<String, Object> headers, Object body) {
        RestAssured.urlEncodingEnabled = false;
        setHttpRequest(params, headers, body);
        Response response = httpRequest.get(path);
        response.then().log().body();
        return response;
    }

    public Response post(String path, Map<String, Object> params, Map<String, Object> headers, Object body) {
        RestAssured.urlEncodingEnabled = false;
        setHttpRequest(params, headers, body);
        Response response = httpRequest.post(path);
        response.then().log().body();
        return response;
    }

    public Response put(String path, Map<String, Object> params, Map<String, Object> headers, Object body) {
        setHttpRequest(params, headers, body);
        Response response = httpRequest.put(path);
        response.then().log().body();
        return response;
    }

    public Response delete(String path, Map<String, Object> params, Map<String, Object> headers, Object body) {
        setHttpRequest(params, headers, body);
        Response response = httpRequest.delete(path);
        response.then().log().body();
        return response;
    }

    public Response patch(String path, Map<String, Object> params, Map<String, Object> headers, Object body) {
        setHttpRequest(params, headers, body);
        Response response = httpRequest.patch(path);
        response.then().log().body();
        return response;
    }

    public Response get(String path, Map<String, Object> params, Map<String, Object> headers) {
        RestAssured.urlEncodingEnabled = false;
        setHttpRequest(params, headers, null);
        Response response = httpRequest.get(path);
        response.then().log().body();
        return response;
    }

    public Response post(String path, Map<String, Object> params, Map<String, Object> headers) {
        RestAssured.urlEncodingEnabled = false;
        setHttpRequest(params, headers, null);
        Response response = httpRequest.post(path);
        response.then().log().body();
        return response;
    }


    public Response put(String path, Map<String, Object> params, Map<String, Object> headers) {
        setHttpRequest(params, headers, null);
        Response response = httpRequest.put(path);
        response.then().log().body();
        return response;
    }

    public Response delete(String path, Map<String, Object> params, Map<String, Object> headers) {
        setHttpRequest(params, headers, null);
        Response response = httpRequest.delete(path);
        response.then().log().body();
        return response;
    }

    public Response patch(String path, Map<String, Object> params, Map<String, Object> headers) {
        setHttpRequest(params, headers, null);
        Response response = httpRequest.patch(path);
        response.then().log().body();
        return response;
    }

    protected void setHttpRequest(Map<String, Object> params, Map<String, Object> headers, Object body) {
        httpRequest = RestAssured.given().log().all(true).baseUri(BASE_URL);
        httpRequest.header("Content-Type", "application/json");
        httpRequest.header("Accept", "application/json");
        if (params != null) {
            httpRequest.queryParams(params);
        }
        if (headers != null) {
            httpRequest.headers(headers);
        }
        if (body != null) {
            httpRequest.body(body);
        }
    }
}

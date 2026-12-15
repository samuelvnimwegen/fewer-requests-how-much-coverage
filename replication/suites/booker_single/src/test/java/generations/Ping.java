package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Ping {

    public Response ping() {
        Response response = given()
                .header("Content-Type", "application/json")
                .when()
                .get(BASE_URL + "/ping");
        return response;
    }

    @Test
    public void pingHealthCheck() {
        Response response = ping();
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertEquals(response.getContentType(), "application/json");
        Assert.assertEquals(response.getBody().asString(), "pong");
    }

    @Test
    public void pingHealthCheckEmptyResponse() {
        Response response = ping();
        Assert.assertNotNull(response);
        Assert.assertNotEquals(response.getBody().asString(), "");
    }

    @Test
    public void pingHealthCheckInvalidMethod() {
        Response response = given()
                .header("Content-Type", "application/json")
                .when()
                .post(BASE_URL + "/ping");
        Assert.assertNotEquals(response.getStatusCode(), 201);
    }

    @Test
    public void pingHealthCheckWrongEndpoint() {
        Response response = given()
                .header("Content-Type", "application/json")
                .when()
                .get(BASE_URL + "/ping123");
        Assert.assertNotEquals(response.getStatusCode(), 201);
    }

    @Test
    public void pingHealthCheckNoContentType() {
        Response response = given()
                .when()
                .get(BASE_URL + "/ping");
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void pingHealthCheckInvalidResponseType() {
        Response response = given()
                .header("Accept", "text/plain")
                .when()
                .get(BASE_URL + "/ping");
        Assert.assertNotEquals(response.getContentType(), "application/json");
    }
}
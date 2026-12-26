package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import client.RestAssuredClient;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Auth extends RestAssuredClient {

    @Test
    public void testValidTokenRetrieval() {
        Response response = post("/auth", null, null, "{\"username\": \"admin\", \"password\": \"password123\"}");
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("token"));
    }

    @Test
    public void testInvalidCredentials() {
        Response response = post("/auth", null, null, "{\"username\": \"invalidUser\", \"password\": \"invalidPassword\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }

    @Test
    public void testMissingUsernameAndPassword() {
        Response response = post("/auth", null, null, "{\"username\": \"\", \"password\": \"\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }

    @Test
    public void testMissingUsername() {
        Response response = post("/auth", null, null, "{\"username\": \"\", \"password\": \"password123\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }

    @Test
    public void testMissingPassword() {
        Response response = post("/auth", null, null, "{\"username\": \"admin\", \"password\": \"\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }

    @Test
    public void testInvalidToken() {
        Response response = post("/auth", null, null, "{\"username\": \"admin\", \"password\": \"password123\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }

    @Test
    public void testValidTokenWithValidCredentials() {
        Response response = post("/auth", null, null, "{\"username\": \"admin\", \"password\": \"password123\"}");
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("token"));
    }

    @Test
    public void testInvalidTokenWithValidCredentials() {
        Response response = post("/auth", null, null, "{\"username\": \"admin\", \"password\": \"password123\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("invalid request"));
    }
}
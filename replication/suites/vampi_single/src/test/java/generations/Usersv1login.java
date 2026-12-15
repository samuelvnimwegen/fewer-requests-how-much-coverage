package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1login extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void loginUserHappyPath() {
        String requestBody = "{\"username\": \"name1\", \"password\": \"pass1\"}";
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("auth_token"));
        Assert.assertEquals(response.jsonPath().getString("message"), "Successfully logged in.");
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void loginUserInvalidUsername() {
        String requestBody = "{\"username\": \"invalidUser\", \"password\": \"pass1\"}";
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is not correct for the given username.");
    }

    @Test
    public void loginUserInvalidPassword() {
        String requestBody = "{\"username\": \"name1\", \"password\": \"wrongPass\"}";
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is not correct for the given username.");
    }

    @Test
    public void loginUserEmptyUsername() {
        String requestBody = "{\"username\": \"\", \"password\": \"pass1\"}";
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is not correct for the given username.");
    }

    @Test
    public void loginUserEmptyPassword() {
        String requestBody = "{\"username\": \"name1\", \"password\": \"\"}";
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is not correct for the given username.");
    }

    @Test
    public void loginUserMissingFields() {
        String requestBody = "{\"username\": \"name1\"}"; // Missing password
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Password is not correct for the given username.");
    }

    @Test
    public void loginUserInvalidJsonFormat() {
        String requestBody = "{\"username\": name1, \"password\": pass1}"; // Invalid JSON
        Response response = post("/users/v1/login", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}
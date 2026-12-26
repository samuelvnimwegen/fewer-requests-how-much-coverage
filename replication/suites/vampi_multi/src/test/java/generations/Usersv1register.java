package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Usersv1register extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void registerUserSuccess() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"name1\", \"password\": \"pass1\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Successfully registered. Login to receive an auth token.");
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void registerUserEmptyParameters() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"\", \"password\": \"\", \"email\": \"\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserInvalidEmailFormat() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"name1\", \"password\": \"pass1\", \"email\": \"invalid-email\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserMissingUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"\", \"password\": \"pass1\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserMissingPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"name1\", \"password\": \"\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserMissingEmail() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"nametolg\", \"password\": \"pass1\", \"email\": \"\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserUsernameTooShort() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"n\", \"password\": \"pass1\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserPasswordTooShort() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"name1\", \"password\": \"p\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserDuplicateUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        String body = "{\"username\": \"name1\", \"password\": \"pass1\", \"email\": \"fixture25\u0040example.invalid\"}";
        Response response = post("/users/v1/register", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}
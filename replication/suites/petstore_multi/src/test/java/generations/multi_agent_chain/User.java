package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class User extends RestAssuredClient {

    @Test
    public void createUserHappyPath() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"username\": \"testuser\", \"password\": \"securepassword\", \"email\": \"fixture5\u0040example.invalid\"}";
        Response response = post("/user", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString().contains("testuser"));
    }

    @Test
    public void createUserMissingEmail() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"username\": \"testuser\", \"password\": \"securepassword\", \"email\": \"\"}";
        Response response = post("/user", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("email is required"));
    }

    @Test
    public void getUserDetailsValidUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user", Map.of("userId", 1), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("<username>"));
    }

    @Test
    public void getUserDetailsNonExistentUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user", Map.of("userId", 999), headers);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("user not found"));
    }

    @Test
    public void updateUserValidParameters() {
        Map<String, Object> headers = Map.of("Content-Type", "application/x-www-form-urlencoded");
        Response response = put("/user", Map.of("userId", 1, "username", "updateduser", "email", "fixture11\u0040example.invalid"), headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("update successful"));
    }

    @Test
    public void updateUserInvalidUserId() {
        Map<String, Object> headers = Map.of("Content-Type", "application/x-www-form-urlencoded");
        Response response = put("/user", Map.of("userId", 999, "username", "updateduser", "email", "fixture11\u0040example.invalid"), headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("user not found"));
    }

    @Test
    public void deleteUserValidUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/user", Map.of("userId", 4), headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
        Assert.assertTrue(response.getBody().asString().isEmpty());
    }

    @Test
    public void deleteUserNonExistentUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/user", Map.of("userId", 999), headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("user not found"));
    }

    @Test
    public void createUserExistingUsername() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"username\": \"existinguser\", \"password\": \"anotherpassword\", \"email\": \"fixture12\u0040example.invalid\"}";
        Response response = post("/user", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 409);
        Assert.assertTrue(response.getBody().asString().contains("username already exists"));
    }

    @Test
    public void getUserDetailsAnotherValidUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user", Map.of("userId", 2), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("<username>"));
    }
}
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
    public void registerUserHappyPath() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "testuser");
        body.put("password", "testpass");
        body.put("email", "fixture22\u0040example.invalid");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Successfully registered. Login to receive an auth token.");
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void registerUserWithMissingUsername() {
        Map<String, Object> body = new HashMap<>();
        body.put("password", "testpass");
        body.put("email", "fixture22\u0040example.invalid");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithMissingPassword() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "testuser");
        body.put("email", "fixture22\u0040example.invalid");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithMissingEmail() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "testuser");
        body.put("password", "testpass");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithInvalidEmailFormat() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "testuser");
        body.put("password", "testpass");
        body.put("email", "invalid-email-format");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithShortPassword() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "testuser");
        body.put("password", "short");
        body.put("email", "fixture22\u0040example.invalid");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithLongUsername() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "thisusernameiswaytoolongtobevalid");
        body.put("password", "testpass");
        body.put("email", "fixture22\u0040example.invalid");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithExistingUsername() {
        // First register the user
        Map<String, Object> body = new HashMap<>();
        body.put("username", "existinguser");
        body.put("password", "testpass");
        body.put("email", "fixture23\u0040example.invalid");
        post("/users/v1/register", null, null, body);

        // Try to register the same user again
        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void registerUserWithEmptyFields() {
        Map<String, Object> body = new HashMap<>();
        body.put("username", "");
        body.put("password", "");
        body.put("email", "");

        Response response = post("/users/v1/register", null, null, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}
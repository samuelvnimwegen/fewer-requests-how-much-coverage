package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Usersv1usernamepassword extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updateUserPasswordHappyPath() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"pass4\"}");
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateUserPasswordMalformedJson() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"pass4");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Malformed Data");
    }

    @Test
    public void updateUserPasswordUnauthorized() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"pass4\"}");
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid token. Please log in again.");
    }

    @Test
    public void updateUserPasswordInvalidUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/invalid_user/password", null, headers, "{\"password\": \"pass4\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Malformed Data");
    }

    @Test
    public void updateUserPasswordEmptyPassword() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"\"}");
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Malformed Data");
    }

    @Test
    public void updateUserPasswordCorrectContentType() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"pass4\"}");
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateUserPasswordResponseFormat() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        headers.put("Accept", "application/json");
        Response response = put("/users/v1/name1/password", null, headers, "{\"password\": \"pass4\"}");
        Assert.assertEquals(response.getStatusCode(), 204);
    }
}
package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;

public class Userlogout extends RestAssuredClient {

    @Test
    public void loginSuccess() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"username\": \"validUser\", \"password\": \"validPassword\"}";
        Response response = post("/user/login", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("sessionToken"));
    }

    @Test
    public void loginFailureInvalidCredentials() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"username\": \"invalidUser\", \"password\": \"invalidPassword\"}";
        Response response = post("/user/login", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void loginFailureMissingParameters() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"username\": \"validUser\"}";
        Response response = post("/user/login", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void logoutSuccess() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"sessionToken\": \"validToken123\"}";
        Response response = post("/user/logout", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void logoutFailureExpiredToken() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"sessionToken\": \"expiredToken456\"}";
        Response response = post("/user/logout", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void logoutFailureInvalidToken() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{\"sessionToken\": \"invalidToken789\"}";
        Response response = post("/user/logout", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void getUserProfileSuccess() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user/profile", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserProfileFailureUnauthorized() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user/profile", null, headers);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void getUserProfileFailureInvalidToken() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user/profile", null, headers);
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void updateUserProfileSuccess() {
        Map<String, Object> headers = Map.of("Content-Type", "application/x-www-form-urlencoded");
        Map<String, Object> params = Map.of("userId", "12345", "name", "NewName");
        Response response = put("/user/update", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updateUserProfileFailureMissingUserId() {
        Map<String, Object> headers = Map.of("Content-Type", "application/x-www-form-urlencoded");
        Map<String, Object> params = Map.of("name", "NewName");
        Response response = put("/user/update", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserProfileFailureInvalidUserId() {
        Map<String, Object> headers = Map.of("Content-Type", "application/x-www-form-urlencoded");
        Map<String, Object> params = Map.of("userId", "abcde", "name", "NewName");
        Response response = put("/user/update", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void partialUpdateUserProfileSuccess() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("userId", "67890", "email", "fixture19\u0040example.invalid");
        Response response = patch("/user/update", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void partialUpdateUserProfileFailureInvalidUserId() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("userId", "invalidId", "email", "fixture19\u0040example.invalid");
        Response response = patch("/user/update", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deleteUserSuccess() {
        Map<String, Object> headers = Map.of("Authorization", "Bearer <token>");
        Map<String, Object> params = Map.of("userId", "12345");
        Response response = delete("/user/delete", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void deleteUserFailureInvalidUserId() {
        Map<String, Object> headers = Map.of("Authorization", "Bearer <token>");
        Map<String, Object> params = Map.of("userId", "invalidId");
        Response response = delete("/user/delete", params, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deleteUserFailureUnauthorized() {
        Map<String, Object> params = Map.of("userId", "12345");
        Response response = delete("/user/delete", params, null, null);
        Assert.assertEquals(response.getStatusCode(), 401);
    }
}
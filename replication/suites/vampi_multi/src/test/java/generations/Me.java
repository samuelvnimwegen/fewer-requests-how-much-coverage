package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

import java.util.HashMap;
import java.util.Map;

public class Me extends RestAssuredClient {

    private final String validToken = "valid_token";
    private final String expiredToken = "expired_token";
    private final String invalidToken = "invalid_token";

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getMeWithValidToken() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + validToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getBoolean("data.admin"));
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void getMeWithExpiredToken() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + expiredToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Signature expired. Please log in again.");
    }

    @Test
    public void getMeWithInvalidToken() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + invalidToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid token. Please log in again.");
    }

    @Test
    public void getMeWithoutToken() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer "); // Missing token
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
    }

    @Test
    public void getMeWithValidTokenCheckResponseStructure() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + validToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getMap("data"));
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void getMeWithValidTokenUserNotAdmin() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + validToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertFalse(response.jsonPath().getBoolean("data.admin"));
    }

    @Test
    public void getMeWithValidTokenUserIsAdmin() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer " + validToken);
        Response response = get("/me", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getBoolean("data.admin"));
    }
}
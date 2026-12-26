package generations;
import java.util.HashMap;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Me extends RestAssuredClient {

    private String validToken = "valid_token"; // Replace with a valid token for testing
    private String invalidToken = "invalid_token"; // Simulate an invalid token
    private String expiredToken = "expired_token"; // Simulate an expired token

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getCurrentUserHappyPath() {
        Response response = get("/me", null, createAuthHeader(validToken), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().get("data"));
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
    }

    @Test
    public void getCurrentUserUnauthorized() {
        Response response = get("/me", null, createAuthHeader(invalidToken), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertTrue(response.jsonPath().getString("message").contains("Invalid token"));
    }

    @Test
    public void getCurrentUserExpiredToken() {
        Response response = get("/me", null, createAuthHeader(expiredToken), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertTrue(response.jsonPath().getString("message").contains("Signature expired"));
    }

    @Test
    public void getCurrentUserWithoutToken() {
        Response response = get("/me", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertTrue(response.jsonPath().getString("message").contains("Invalid token"));
    }

    @Test
    public void getCurrentUserWithNullToken() {
        Response response = get("/me", null, createAuthHeader(null), null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertTrue(response.jsonPath().getString("message").contains("Invalid token"));
    }

    private Map<String, Object> createAuthHeader(String token) {
        Map<String, Object> headers = new HashMap<>();
        if (token != null) {
            headers.put("Authorization", "Bearer " + token);
        }
        return headers;
    }
}
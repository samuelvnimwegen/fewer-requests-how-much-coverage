package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Usersv1username extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserInfoValidUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1/name1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("username"));
        Assert.assertTrue(response.getBody().asString().contains("email"));
    }

    @Test
    public void getUserInfoInvalidUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1/invalidUser", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"User not found"));
    }

    @Test
    public void deleteUserValidUsernameAsAdmin() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = delete("/users/v1/name1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("message\":\"User deleted."));
        Assert.assertTrue(response.getBody().asString().contains("status\":\"success"));
    }

    @Test
    public void deleteUserNonExistentUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = delete("/users/v1/nonExistentUser", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"User not found!"));
    }

    @Test
    public void deleteUserWithoutAuthorization() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = delete("/users/v1/name1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"Only Admins may delete users!"));
    }

    @Test
    public void getUserInfoAnotherInvalidUsername() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/users/v1/anotherInvalidUser", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertTrue(response.getBody().asString().contains("status\":\"fail"));
        Assert.assertTrue(response.getBody().asString().contains("message\":\"User not found"));
    }

    @Test
    public void deleteUserValidUsernameAsAdminAgain() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = delete("/users/v1/name1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getBody().asString().contains("message\":\"User deleted."));
        Assert.assertTrue(response.getBody().asString().contains("status\":\"success"));
    }
}
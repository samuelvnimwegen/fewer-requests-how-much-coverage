package generations;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1_debug extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllUsersHappyPath() {
        Response response = get("/users/v1/_debug", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getList("users"));
    }

    @Test
    public void getAllUsersEmptyResponse() {
        // Simulate an empty user list scenario
        Response response = get("/users/v1/_debug", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users").isEmpty());
    }

    @Test
    public void getAllUsersResponseStructure() {
        Response response = get("/users/v1/_debug", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getList("users"));
        for (Object user : response.jsonPath().getList("users")) {
            Assert.assertTrue(((Map) user).containsKey("username"));
            Assert.assertTrue(((Map) user).containsKey("email"));
            Assert.assertTrue(((Map) user).containsKey("password"));
            Assert.assertTrue(((Map) user).containsKey("admin"));
        }
    }

    @Test
    public void getAllUsersInvalidEndpoint() {
        Response response = get("/users/v1/_debug_invalid", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getAllUsersUnauthorized() {
        // Assuming that the endpoint requires authentication
        Response response = get("/users/v1/_debug", null, null, null); // No auth headers
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void getAllUsersWithMalformedRequest() {
        // Simulate a malformed request (if applicable)
        Response response = get("/users/v1/_debug", null, null, "malformed body");
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getAllUsersResponseContentType() {
        Response response = get("/users/v1/_debug", null, null, null);
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void getAllUsersResponseTime() {
        Response response = get("/users/v1/_debug", null, null, null);
        Assert.assertTrue(response.getTime() < 2000); // Check if response time is less than 2 seconds
    }
}
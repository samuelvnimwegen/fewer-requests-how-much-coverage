package generations;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1 extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getAllUsersHappyPath() {
        Response response = get("/users/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getList("users"));
    }

    @Test
    public void getAllUsersEmptyResponse() {
        // Assuming we can clear the database for this test
        Response clearResponse = get("/clearDB", null, null, null);
        Assert.assertEquals(clearResponse.getStatusCode(), 200);

        Response response = get("/users/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getList("users").size(), 0);
    }

    @Test
    public void getAllUsersInvalidEndpoint() {
        Response response = get("/users/v2", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getAllUsersWithInvalidMethod() {
        // Testing with a POST request instead of GET
        Response response = post("/users/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 405); // Method Not Allowed
    }

    @Test
    public void getAllUsersWithHeaders() {
        Response response = get("/users/v1", null, Map.of("Authorization", "Bearer token"), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getList("users"));
    }

    @Test
    public void getAllUsersWithMalformedRequest() {
        Response response = get("/users/v1", Map.of("malformedParam", "invalid"), null, null);
        Assert.assertEquals(response.getStatusCode(), 200); // Should still return 200
        Assert.assertNotNull(response.jsonPath().getList("users"));
    }

    @Test
    public void getAllUsersResponseStructure() {
        Response response = get("/users/v1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getList("users").size() > 0);
        for (Object user : response.jsonPath().getList("users")) {
            Assert.assertNotNull(((Map) user).get("email"));
            Assert.assertNotNull(((Map) user).get("username"));
        }
    }

    @Test
    public void getAllUsersResponseContentType() {
        Response response = get("/users/v1", null, null, null);
        Assert.assertEquals(response.getContentType(), "application/json");
    }
}
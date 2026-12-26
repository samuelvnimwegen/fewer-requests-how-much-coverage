package generations;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Createdb extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("message"));
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationSuccess() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationMultipleCalls() {
        for (int i = 0; i < 5; i++) {
            Response response = get("/createdb", null, null, null);
            Assert.assertEquals(response.getStatusCode(), 200);
            Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
        }
    }

    @Test
    public void testDatabaseCreationWithHeaders() {
        Response response = get("/createdb", null, Map.of("Authorization", "Bearer token"), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationWithInvalidHeaders() {
        Response response = get("/createdb", null, Map.of("Authorization", "Invalid token"), null);
        Assert.assertEquals(response.getStatusCode(), 200); // Assuming the endpoint does not validate headers
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationWithQueryParams() {
        Response response = get("/createdb", Map.of("force", "true"), null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationWithDifferentQueryParams() {
        Response response = get("/createdb", Map.of("force", "false"), null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }

    @Test
    public void testDatabaseCreationResponseType() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getContentType(), "application/json");
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testDatabaseCreationEdgeCase() {
        // Simulating a scenario where the database is already created
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("message"), "Database populated.");
    }
}
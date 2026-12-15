package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Createdb extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testCreateDbHappyPath() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/createdb", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), "{\"message\": \"Database populated.\"}");
    }

    @Test
    public void testCreateDbMissingAcceptHeader() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateDbUnsupportedAcceptHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "text/plain");
        Response response = get("/createdb", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void testCreateDbEmptyAcceptHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "");
        Response response = get("/createdb", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateDbWithPostMethod() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = post("/createdb", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 405);
    }

    @Test
    public void testCreateDbWithExtraHeaders() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        headers.put("X-Extra-Header", "test");
        Response response = get("/createdb", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), "{\"message\": \"Database populated.\"}");
    }

    @Test
    public void testCreateDbMultipleRequests() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        for (int i = 0; i < 5; i++) {
            Response response = get("/createdb", null, headers, null);
            Assert.assertEquals(response.getStatusCode(), 200);
            Assert.assertEquals(response.getBody().asString(), "{\"message\": \"Database populated.\"}");
        }
    }
}
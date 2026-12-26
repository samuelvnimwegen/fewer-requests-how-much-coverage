package generations;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Home extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getHomeHappyPath() {
        Response response = get("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("message"));
        Assert.assertNotNull(response.jsonPath().getString("help"));
        Assert.assertNotNull(response.jsonPath().getInt("vulnerable"));
    }

    @Test
    public void getHomeResponseStructure() {
        Response response = get("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.jsonPath().getString("message").contains("VAmPI"));
        Assert.assertTrue(response.jsonPath().getString("help").contains("vulnerable on purpose API"));
        Assert.assertEquals(response.jsonPath().getInt("vulnerable"), 1);
    }

    @Test
    public void getHomeContentType() {
        Response response = get("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void getHomeInvalidMethod() {
        Response response = post("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 405); // Method Not Allowed
    }

    @Test
    public void getHomeWithHeaders() {
        Response response = get("/", null, Map.of("Accept", "application/json"), null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void getHomeWithInvalidHeader() {
        Response response = get("/", null, Map.of("Accept", "text/plain"), null);
        Assert.assertEquals(response.getStatusCode(), 200); // Still returns 200, but content type will be json
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void getHomeEmptyRequest() {
        Response response = get("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("message"));
    }

    @Test
    public void getHomeMultipleRequests() {
        for (int i = 0; i < 10; i++) {
            Response response = get("/", null, null, null);
            Assert.assertEquals(response.getStatusCode(), 200);
            Assert.assertNotNull(response.jsonPath().getString("message"));
        }
    }
}
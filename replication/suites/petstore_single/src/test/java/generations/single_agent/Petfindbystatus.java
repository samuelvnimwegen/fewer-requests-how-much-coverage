package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Petfindbystatus extends RestAssuredClient {

    @Test
    public void testFindPetsByStatusAvailable() {
        Map<String, Object> params = Map.of("status", "available");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void testFindPetsByStatusPending() {
        Map<String, Object> params = Map.of("status", "pending");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void testFindPetsByStatusSold() {
        Map<String, Object> params = Map.of("status", "sold");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void testFindPetsByMultipleStatus() {
        Map<String, Object> params = Map.of("status", "available,pending");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void testFindPetsByInvalidStatus() {
        Map<String, Object> params = Map.of("status", "invalidStatus");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testFindPetsByEmptyStatus() {
        Map<String, Object> params = Map.of("status", "");
        Response response = get("/pet/findByStatus", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testFindPetsByStatusWithXMLResponse() {
        Map<String, Object> params = Map.of("status", "available");
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/pet/findByStatus", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/xml"));
    }
}
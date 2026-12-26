package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Storeinventory extends RestAssuredClient {

    @Test
    public void testGetAvailableInventory() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "available");
        Response response = get("/store/inventory", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testGetPendingInventory() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "pending");
        Response response = get("/store/inventory", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testGetSoldInventory() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "sold");
        Response response = get("/store/inventory", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testGetDiscontinuedInventory() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "discontinued");
        Response response = get("/store/inventory", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testAddNewInventoryItem() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"name\": \"New Item\", \"status\": \"available\", \"image\": \"jpegImage.jpeg\" }";
        Response response = post("/store/inventory", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void testAddNewInventoryItemWithUnsupportedImage() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"name\": \"Invalid Image Item\", \"status\": \"available\", \"image\": \"unsupportedformat.txt\" }";
        Response response = post("/store/inventory", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testUpdateInventoryItem() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"id\": \"123\", \"status\": \"sold\" }";
        Response response = put("/store/inventory", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testDeleteInventoryItem() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/inventory/123", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void testDeleteNonExistentInventoryItem() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/inventory/999", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void testGetAvailableInventoryWhenNoneExists() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "available");
        Response response = get("/store/inventory", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), "[]"); // Expecting an empty array
    }
}
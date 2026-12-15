package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;

public class Storeinventory extends RestAssuredClient {

    @Test
    public void testGetInventorySuccess() {
        // Test the happy path where the request is successful
        Map<String, Object> headers = Map.of("api_key", "valid_api_key");
        Response response = get("/store/inventory", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getContentType(), "application/json");
        
        // Validate the response body structure
        Map<String, Integer> inventory = response.jsonPath().getMap("$");
        Assert.assertNotNull(inventory);
        for (Map.Entry<String, Integer> entry : inventory.entrySet()) {
            Assert.assertTrue(entry.getValue() instanceof Integer);
        }
    }

    @Test
    public void testGetInventoryWithoutApiKey() {
        // Test the scenario where the API key is missing
        Response response = get("/store/inventory", null, null);
        Assert.assertEquals(response.getStatusCode(), 401); // Assuming 401 Unauthorized for missing API key
    }

    @Test
    public void testGetInventoryWithInvalidApiKey() {
        // Test the scenario where the API key is invalid
        Map<String, Object> headers = Map.of("api_key", "invalid_api_key");
        Response response = get("/store/inventory", null, headers);
        Assert.assertEquals(response.getStatusCode(), 403); // Assuming 403 Forbidden for invalid API key
    }

    @Test
    public void testGetInventoryResponseContentType() {
        // Test to ensure the response content type is JSON
        Map<String, Object> headers = Map.of("api_key", "valid_api_key");
        Response response = get("/store/inventory", null, headers);
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void testGetInventoryEmptyResponse() {
        // Test the scenario where the inventory is empty
        // This is a hypothetical test assuming the system can have an empty inventory
        Map<String, Object> headers = Map.of("api_key", "valid_api_key");
        Response response = get("/store/inventory", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        
        Map<String, Integer> inventory = response.jsonPath().getMap("$");
        Assert.assertNotNull(inventory);
        Assert.assertTrue(inventory.isEmpty(), "Inventory should be empty");
    }
}
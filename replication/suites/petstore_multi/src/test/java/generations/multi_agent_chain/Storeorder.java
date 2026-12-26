package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Storeorder extends RestAssuredClient {

    @Test
    public void createOrderHappyPath() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": 12345, \"petId\": 1, \"quantity\": 2, \"status\": \"placed\", \"complete\": true}";
        Response response = post("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void createOrderWithDifferentStatus() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": 67890, \"petId\": 2, \"quantity\": 1, \"status\": \"shipped\", \"complete\": false}";
        Response response = post("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void createOrderWithCanceledStatus() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": \"abcde\", \"petId\": 3, \"quantity\": 5, \"status\": \"canceled\", \"complete\": false}";
        Response response = post("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void createOrderWithInvalidOrderId() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": \"invalid_id\", \"petId\": 4, \"quantity\": 3, \"status\": \"placed\", \"complete\": true}";
        Response response = post("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void retrieveExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order", Map.of("orderId", 12345), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void retrieveNonExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order", Map.of("orderId", 99999), headers);
        Assert.assertEquals(response.getStatusCode(), 404);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void deleteExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/order", Map.of("orderId", 12345), headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void deleteNonExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/order", Map.of("orderId", 99999), headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void updateExistingOrder() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": 12345, \"petId\": 1, \"quantity\": 3, \"status\": \"delivered\", \"complete\": true}";
        Response response = put("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void partiallyUpdateExistingOrder() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": 12345, \"status\": \"shipped\"}";
        Response response = patch("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void partiallyUpdateNonExistingOrder() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"orderId\": 99999, \"status\": \"placed\"}";
        Response response = patch("/store/order", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 404);
        // Additional assertions can be added to validate response body
    }
}
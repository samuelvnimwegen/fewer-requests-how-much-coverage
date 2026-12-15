package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Storeorderorderid extends RestAssuredClient {

    // Test for GET /store/order/{orderId} with valid orderId
    @Test
    public void testGetOrderByIdValid() {
        for (int orderId = 1; orderId <= 10; orderId++) {
            Response response = get("/store/order/" + orderId, null, null);
            Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 for orderId: " + orderId);
            Assert.assertTrue(response.getContentType().contains("application/json") || response.getContentType().contains("application/xml"), "Expected JSON or XML response");
        }
    }

    // Test for GET /store/order/{orderId} with invalid orderId (out of range)
    @Test
    public void testGetOrderByIdInvalidOutOfRange() {
        int[] invalidOrderIds = {0, 11, -1, 100};
        for (int orderId : invalidOrderIds) {
            Response response = get("/store/order/" + orderId, null, null);
            Assert.assertEquals(response.getStatusCode(), 404, "Expected status code 404 for orderId: " + orderId);
        }
    }

    // Test for GET /store/order/{orderId} with invalid orderId (non-integer)
    @Test
    public void testGetOrderByIdInvalidNonInteger() {
        String[] invalidOrderIds = {"abc", "1.5", "!"};
        for (String orderId : invalidOrderIds) {
            Response response = get("/store/order/" + orderId, null, null);
            Assert.assertEquals(response.getStatusCode(), 400, "Expected status code 400 for orderId: " + orderId);
        }
    }

    // Test for DELETE /store/order/{orderId} with valid orderId
    @Test
    public void testDeleteOrderValid() {
        int validOrderId = 1; // Assuming orderId 1 exists for deletion
        Response response = delete("/store/order/" + validOrderId, null, null, null);
        Assert.assertTrue(response.getStatusCode() == 200 || response.getStatusCode() == 404, "Expected status code 200 or 404 for orderId: " + validOrderId);
    }

    // Test for DELETE /store/order/{orderId} with invalid orderId (negative and zero)
    @Test
    public void testDeleteOrderInvalidNegativeOrZero() {
        int[] invalidOrderIds = {0, -1, -10};
        for (int orderId : invalidOrderIds) {
            Response response = delete("/store/order/" + orderId, null, null, null);
            Assert.assertEquals(response.getStatusCode(), 400, "Expected status code 400 for orderId: " + orderId);
        }
    }

    // Test for DELETE /store/order/{orderId} with invalid orderId (non-integer)
    @Test
    public void testDeleteOrderInvalidNonInteger() {
        String[] invalidOrderIds = {"abc", "1.5", "!"};
        for (String orderId : invalidOrderIds) {
            Response response = delete("/store/order/" + orderId, null, null, null);
            Assert.assertEquals(response.getStatusCode(), 400, "Expected status code 400 for orderId: " + orderId);
        }
    }
}
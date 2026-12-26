package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Storeorderorderid extends RestAssuredClient {

    @Test
    public void getOrder1() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/1", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder2() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/2", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createOrder3() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String orderJson = "{ \"orderId\": 3, \"product\": \"item\", \"quantity\": 1 }";
        Response response = post("/store/order/3", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void deleteOrder4() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/order/4", Map.of(), headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void getOrder5() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/5", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder6() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/6", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder7() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/7", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder8() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/8", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder9() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/9", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getOrder10() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/10", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void deleteNonExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/store/order/999", Map.of(), headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getOrder1WithXML() {
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/store/order/1", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void createOrder3WithMissingFields() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String orderJson = "{ \"orderId\": 3 }";
        Response response = post("/store/order/3", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateOrder3() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String orderJson = "{ \"orderId\": 3, \"product\": \"updatedItem\", \"quantity\": 2 }";
        Response response = put("/store/order/3", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getNonExistingOrder() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/store/order/999", Map.of(), headers);
        Assert.assertEquals(response.getStatusCode(), 404);
    }
}
package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Storeorder extends RestAssuredClient {

    @Test
    public void placeOrderValidRequest() {
        String orderJson = "{ \"id\": 1, \"petId\": 2, \"quantity\": 3, \"shipDate\": \"2023-10-10T10:00:00Z\", \"status\": \"placed\", \"complete\": true }";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getContentType(), "application/json");
    }

    @Test
    public void placeOrderInvalidRequestMissingFields() {
        String orderJson = "{ \"id\": 1, \"petId\": 2 }"; // Missing quantity, shipDate, status, complete
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void placeOrderInvalidRequestInvalidStatus() {
        String orderJson = "{ \"id\": 1, \"petId\": 2, \"quantity\": 3, \"shipDate\": \"2023-10-10T10:00:00Z\", \"status\": \"invalid\", \"complete\": true }";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void placeOrderValidRequestXMLResponse() {
        String orderJson = "{ \"id\": 1, \"petId\": 2, \"quantity\": 3, \"shipDate\": \"2023-10-10T10:00:00Z\", \"status\": \"approved\", \"complete\": false }";
        Map<String, Object> headers = Map.of("Content-Type", "application/json", "Accept", "application/xml");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getContentType(), "application/xml");
    }

    @Test
    public void placeOrderEmptyRequestBody() {
        String orderJson = "{}"; // Empty JSON object
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void placeOrderInvalidContentType() {
        String orderJson = "<Order><id>1</id><petId>2</petId><quantity>3</quantity><shipDate>2023-10-10T10:00:00Z</shipDate><status>placed</status><complete>true</complete></Order>";
        Map<String, Object> headers = Map.of("Content-Type", "application/xml");
        Response response = post("/store/order", null, headers, orderJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}
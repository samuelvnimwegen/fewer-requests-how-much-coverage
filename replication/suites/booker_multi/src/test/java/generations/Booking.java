package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import client.RestAssuredClient;
import java.util.Map;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Booking extends RestAssuredClient {

    @Test
    public void testGetAllBookingIdsWithValidParameters() {
        Response response = get("/booking", 
            Map.of("firstname", "John", "lastname", "Doe", "checkin", "2023-10-01", "checkout", "2023-10-10"), 
            Map.of("Accept", "application/json")
        );
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void testGetAllBookingIdsWithNoParameters() {
        Response response = get("/booking", null, Map.of("Accept", "application/json"));
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void testGetAllBookingIdsWithInvalidDateFormat() {
        Response response = get("/booking", 
            Map.of("checkin", "01-10-2023", "checkout", "10-10-2023"), 
            Map.of("Accept", "application/json")
        );
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateBookingWithValidObject() {
        String requestBody = "{ \"firstname\": \"John\", \"lastname\": \"Doe\", \"checkin\": \"2023-10-01\", \"checkout\": \"2023-10-10\" }";
        Response response = post("/booking", null, Map.of("Content-Type", "application/json"), requestBody);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void testCreateBookingWithInvalidObject() {
        String requestBody = "{ \"firstname\": \"John\" }";
        Response response = post("/booking", null, Map.of("Content-Type", "application/json"), requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testGetAllBookingIdsWithValidParametersXml() {
        Response response = get("/booking", 
            Map.of("firstname", "John", "lastname", "Doe", "checkin", "2023-10-01", "checkout", "2023-10-10"), 
            Map.of("Accept", "application/xml")
        );
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("<bookingid>"));
    }

    @Test
    public void testCreateBookingWithValidObjectXml() {
        String requestBody = "<Booking><firstname>John</firstname><lastname>Doe</lastname><checkin>2023-10-01</checkin><checkout>2023-10-10</checkout></Booking>";
        Response response = post("/booking", null, Map.of("Content-Type", "application/xml"), requestBody);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("<bookingid>"));
    }

    @Test
    public void testGetAllBookingIdsWithMissingParameters() {
        Response response = get("/booking", 
            Map.of("firstname", "John", "lastname", "Doe", "checkin", "2023-10-01"), 
            Map.of("Accept", "application/json")
        );
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreateAnotherBookingWithValidObject() {
        String requestBody = "{ \"firstname\": \"Jane\", \"lastname\": \"Smith\", \"checkin\": \"2023-11-01\", \"checkout\": \"2023-11-10\" }";
        Response response = post("/booking", null, Map.of("Content-Type", "application/json"), requestBody);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }

    @Test
    public void testGetBookingIdsForJane() {
        Response response = get("/booking", 
            Map.of("firstname", "Jane", "lastname", "Smith", "checkin", "2023-11-01", "checkout", "2023-11-10"), 
            Map.of("Accept", "application/json")
        );
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        Assert.assertTrue(response.getBody().asString().contains("bookingid"));
    }
}
package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import client.RestAssuredClient;
import java.util.Map;

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Bookingid extends RestAssuredClient {

    // Define status codes
    private static final int STATUS_CODE_SUCCESS = 200;
    private static final int STATUS_CODE_NOT_FOUND = 404;
    private static final int STATUS_CODE_BAD_REQUEST = 400;

    @Test
    public void testGetBookingValidId() {
        int bookingId = 1;
        Response response = get("/booking/" + bookingId, null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Booking Information: " + response.getBody().asString());
    }

    @Test
    public void testGetBookingInvalidId() {
        int bookingId = 9999;
        Response response = get("/booking/" + bookingId, null, null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_NOT_FOUND);
        System.out.println("There is no record for the id #" + bookingId);
    }

    @Test
    public void testGetBookingWithAuth() {
        int bookingId = 1;
        Response response = get("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"));
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Booking Information: " + response.getBody().asString());
    }

    @Test
    public void testUpdateBookingValid() {
        int bookingId = 1;
        Object validBookingObject = Map.of(
                "firstname", "FixtureGivenOne",
                "lastname", "FixtureFamilyOne",
                "totalprice", 5,
                "depositpaid", true,
                "bookingdates", Map.of(
                        "checkin", "01/01/2023",
                        "checkout", "02/01/2023"
                ),
                "additionalneeds", ""
        );// Replace with actual booking object
        Response response = put("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), validBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Updated Booking Information: " + response.getBody().asString());
    }

    @Test
    public void testUpdateBookingInvalidAuth() {
        int bookingId = 1;
        Object validBookingObject = Map.of(
                "firstname", "FixtureGivenOne",
                "lastname", "FixtureFamilyOne",
                "totalprice", 5,
                "depositpaid", true,
                "bookingdates", Map.of(
                        "checkin", "01/01/2023",
                        "checkout", "02/01/2023"
                ),
                "additionalneeds", "");

        Response response = put("/booking/" + bookingId, null, Map.of("Authorization", "Bearer invalid_token"), validBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_BAD_REQUEST);
        System.out.println("Invalid request due to invalid token.");
    }

    @Test
    public void testUpdateBookingInvalidBody() {
        int bookingId = 1;
        Object invalidBookingObject = Map.of(
                "firstname", true,
                "lastname", "FixtureFamilyOne",
                "totalprice", "eight",
                "dmcaa", true,
                "bookingdates", Map.of(
                        "checkin", "01/01/2023",
                        "checkout", "02/01/2023"
                ),
                "additionalneeds", "");

        Response response = put("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), invalidBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_BAD_REQUEST);
        System.out.println("Invalid request due to invalid body.");
    }

    @Test
    public void testPartialUpdateBookingValid() {
        int bookingId = 1;
        Object validPartialBookingObject = Map.of(
                "firstname", "FixtureGivenOne",
                "lastname", "FixtureFamilyOne",
                "totalprice", 5);
        Response response = patch("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), validPartialBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Partially Updated Booking Information: " + response.getBody().asString());
    }

    @Test
    public void testPartialUpdateBookingInvalidAuth() {
        int bookingId = 1;

        Object validPartialBookingObject = Map.of(
                "firstname", "FixtureGivenOne",
                "lastname", "FixtureFamilyOne",
                "totalprice", 5);

        Response response = patch("/booking/" + bookingId, null, Map.of("Authorization", "Bearer invalid_token"), validPartialBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_BAD_REQUEST);
        System.out.println("Invalid request due to invalid token.");
    }

    @Test
    public void testPartialUpdateBookingInvalidBody() {
        int bookingId = 1;
        Object invalidPartialBookingObject = Map.of(
                "firstname", true,
                "lastname", 12,
                "totalprice", "eight");
        Response response = patch("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), invalidPartialBookingObject);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_BAD_REQUEST);
        System.out.println("Invalid request due to invalid body.");
    }

    @Test
    public void testDeleteBookingValid() {
        int bookingId = 1;
        Response response = delete("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_SUCCESS);
        System.out.println("Booking deleted successfully.");
    }

    @Test
    public void testDeleteBookingInvalidId() {
        int bookingId = 9999;
        Response response = delete("/booking/" + bookingId, null, Map.of("Authorization", "Bearer valid_token"), null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_NOT_FOUND);
        System.out.println("There is no record for the id #" + bookingId);
    }

    @Test
    public void testDeleteBookingInvalidAuth() {
        int bookingId = 1;
        Response response = delete("/booking/" + bookingId, null, Map.of("Authorization", "Bearer invalid_token"), null);
        Assert.assertEquals(response.getStatusCode(), STATUS_CODE_NOT_FOUND);
        System.out.println("Invalid request due to invalid token.");
    }
}